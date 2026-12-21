import assert from 'node:assert/strict';
import test from 'node:test';
import {
	cameraFor,
	compareWorlds,
	firstDivergentTick,
	formatClock,
	isWorldSnapshot,
	lerpPosition,
	residentPixelPositions,
	residentWorldEvents,
	worldFingerprint,
	roadCells
} from '../src/lib/world/model.ts';

const place = (place_id, x, y) => ({
	place_id,
	title: place_id,
	kind: 'other',
	x,
	y,
	restores: { satiety: 0, energy: 0 }
});

const resident = (agent_id, x, y, extra = {}) => ({
	agent_id,
	home_id: 'home',
	x,
	y,
	place_id: null,
	destination_id: null,
	goal: 'idle',
	scripted_to: null,
	hold_until: null,
	satiety: 50,
	energy: 50,
	...extra
});

test('roads follow the X-then-Y movement rule and skip place cells', () => {
	const cells = roadCells([place('a', 0, 0), place('b', 2, 1)]);
	assert.deepEqual([...cells].sort(), ['1,0', '2,0']);
});

test('clock formatting pads hours and minutes', () => {
	assert.equal(formatClock({ day: 2, hour: 6, minute: 5, phase: 'morning' }), '06:05');
});

test('world snapshot guard rejects partial objects', () => {
	assert.equal(isWorldSnapshot(null), false);
	assert.equal(isWorldSnapshot({ width: 1, height: 1, places: [], residents: [] }), false);
	assert.equal(
		isWorldSnapshot({
			width: 1,
			height: 1,
			places: [],
			residents: [],
			clock: { day: 1, hour: 0, minute: 0, phase: 'night' }
		}),
		true
	);
});

test('resident events are filtered by agent, kind and tick, newest first', () => {
	const events = [
		{ tick: 1, event_id: 'depart_rosa_1', kind: 'depart', payload: { agent: 'rosa' } },
		{ tick: 3, event_id: 'arrive_rosa_3', kind: 'arrive', payload: { agent: 'rosa' } },
		{ tick: 2, event_id: 'arrive_davi_2', kind: 'arrive', payload: { agent: 'davi' } },
		{ tick: 2, event_id: 'msg', kind: 'message', payload: { agent: 'rosa' } },
		{ tick: 9, event_id: 'need_rosa_satiety_9', kind: 'need', payload: { agent: 'rosa' } }
	];
	assert.deepEqual(
		residentWorldEvents(events, 'rosa', 5).map((event) => event.event_id),
		['arrive_rosa_3', 'depart_rosa_1']
	);
});

test('world comparison reports per-resident deltas and divergence', () => {
	const left = { residents: [resident('rosa', 1, 1, { energy: 82 })] };
	const right = { residents: [resident('rosa', 1, 1, { energy: 51 })] };
	const [row] = compareWorlds(left, right);
	assert.equal(row.sameCell, true);
	assert.equal(row.energyDelta, -31);
	assert.equal(firstDivergentTick(['a', 'b', 'c'], ['a', 'b', 'x']), 2);
	assert.equal(firstDivergentTick(['a'], ['a']), null);
});

test('shared cells spread residents; interpolation clamps progress', () => {
	const positions = residentPixelPositions([resident('a', 0, 0), resident('b', 0, 0)], 16);
	assert.deepEqual(positions.get('a'), { x: 20.5, y: 24 });
	assert.deepEqual(positions.get('b'), { x: 27.5, y: 24 });
	assert.deepEqual(lerpPosition({ x: 0, y: 0 }, { x: 10, y: 4 }, 2), { x: 10, y: 4 });
	assert.deepEqual(lerpPosition(undefined, { x: 3, y: 3 }, 0.5), { x: 3, y: 3 });
});

test('camera fits integer scale and clamps the followed view to the map', () => {
	assert.deepEqual(cameraFor(1000, 700, 224, 160, null), { scale: 4, offsetX: 52, offsetY: 30 });
	assert.deepEqual(cameraFor(366, 261, 224, 160, null), { scale: 1.5, offsetX: 15, offsetY: 11 });
	const followed = cameraFor(500, 300, 224, 160, { x: 0, y: 0 });
	assert.equal(followed.scale, 2);
	assert.equal(followed.offsetX, 26);
	assert.equal(followed.offsetY, 0);
});

test('world fingerprint ignores branch metadata and tracks residents', () => {
	const a = { residents: [resident('rosa', 1, 1)] };
	const b = { residents: [resident('rosa', 1, 2)] };
	assert.equal(worldFingerprint(a), worldFingerprint({ residents: [resident('rosa', 1, 1)] }));
	assert.notEqual(worldFingerprint(a), worldFingerprint(b));
	assert.equal(worldFingerprint(null), null);
});
