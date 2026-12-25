import assert from 'node:assert/strict';
import test from 'node:test';
import {
	alongPath,
	bridgeCells,
	cameraFor,
	cellRoute,
	needMemories,
	obstacleCells,
	obstacleTiles,
	pixelCell,
	cellPixel,
	roadCellsAround,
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

// The footbridge river: x=6 blocked except the bridge at y=2 and the ford at y=7.
const river = [
	{ x: 6, y: 0, width: 1, height: 2 },
	{ x: 6, y: 3, width: 1, height: 4 },
	{ x: 3, y: 3, width: 2, height: 1 }
];

test('obstacle cells expand rectangles; later cells are barriers', () => {
	assert.deepEqual([...obstacleCells([{ x: 1, y: 2, width: 2, height: 1 }])], ['1,2', '2,2']);
	assert.equal(obstacleCells(undefined).size, 0);
	const tiles = obstacleTiles([...river, { x: 6, y: 2, width: 1, height: 1 }], river);
	assert.equal(tiles.get('6,0'), 'water');
	assert.equal(tiles.get('6,2'), 'barrier');
	assert.equal(tiles.size, 9);
});

test('a one-cell gap between water cells is a footbridge', () => {
	// (5,3) sits between the pond and the river: land, not a bridge.
	assert.deepEqual([...bridgeCells(river, 12, 8)], [['6,2', 'ew']]);
	const channel = [
		{ x: 0, y: 1, width: 2, height: 1 },
		{ x: 3, y: 1, width: 2, height: 1 }
	];
	assert.deepEqual([...bridgeCells(channel, 5, 3)], [['2,1', 'ns']]);
	assert.equal(bridgeCells(undefined, 5, 3).size, 0);
});

test('routes follow the engines: east-west-south-north ties, detour when closed', () => {
	const open = obstacleCells(river);
	// Through the footbridge (matches the open branch: tick 9 Cauã is at 7,2).
	const straight = cellRoute(12, 8, open, { x: 3, y: 2 }, { x: 9, y: 2 });
	assert.deepEqual(
		straight.map((c) => `${c.x},${c.y}`),
		['3,2', '4,2', '5,2', '6,2', '7,2', '8,2', '9,2']
	);
	// Closed bridge: the walk goes south around the river through (6,7).
	const closed = obstacleCells([...river, { x: 6, y: 2, width: 1, height: 1 }]);
	const detour = cellRoute(12, 8, closed, { x: 3, y: 2 }, { x: 9, y: 2 });
	assert.ok(detour.some((c) => c.x === 6 && c.y === 7));
	assert.ok(detour.every((c) => !closed.has(`${c.x},${c.y}`)));
	for (let i = 1; i < detour.length; i += 1) {
		assert.equal(
			Math.abs(detour[i].x - detour[i - 1].x) + Math.abs(detour[i].y - detour[i - 1].y),
			1
		);
	}
	// Without obstacles the tie-breaking is the legacy X-then-Y walk.
	const plain = cellRoute(4, 4, new Set(), { x: 0, y: 0 }, { x: 2, y: 2 });
	assert.deepEqual(
		plain.map((c) => `${c.x},${c.y}`),
		['0,0', '1,0', '2,0', '2,1', '2,2']
	);
	// Cut off from the target, it steps as on an empty grid, like the engines.
	const walled = obstacleCells([{ x: 1, y: 0, width: 1, height: 2 }]);
	assert.deepEqual(cellRoute(3, 2, walled, { x: 0, y: 0 }, { x: 2, y: 0 }), [
		{ x: 0, y: 0 },
		{ x: 1, y: 0 },
		{ x: 2, y: 0 }
	]);
});

test('roads avoid obstacles and match the legacy rule without them', () => {
	const places = [place('a', 3, 2), place('b', 9, 2)];
	assert.deepEqual(roadCellsAround(12, 8, places, undefined), roadCells(places));
	const wall = [{ x: 5, y: 0, width: 1, height: 8 }];
	const roads = roadCellsAround(12, 8, places, wall);
	assert.ok(!roads.has('5,2'));
	const around = roadCellsAround(12, 8, places, river);
	assert.ok(around.has('6,2'));
	assert.ok([...around].every((key) => !obstacleCells(river).has(key)));
});

test('path interpolation walks cell by cell and pixels round-trip', () => {
	const points = [
		{ x: 0, y: 0 },
		{ x: 10, y: 0 },
		{ x: 10, y: 10 }
	];
	assert.deepEqual(alongPath(points, 0.25), { x: 5, y: 0 });
	assert.deepEqual(alongPath(points, 0.75), { x: 10, y: 5 });
	assert.deepEqual(alongPath(points, 1), { x: 10, y: 10 });
	assert.deepEqual(alongPath([{ x: 3, y: 4 }], 0.5), { x: 3, y: 4 });
	assert.deepEqual(pixelCell(cellPixel({ x: 5, y: 7 }, 16), 16), { x: 5, y: 7 });
	assert.deepEqual(pixelCell({ x: 31, y: 24 }, 16), { x: 0, y: 0 });
});

test('need memories keep only the owner, with evidence and appraisal, newest first', () => {
	const snapshot = {
		memories: [
			{
				memory_id: 'need_caua_satiety_6_caua',
				agent_id: 'caua',
				text: 'I got hungry at Estaleiro.',
				created_tick: 6
			},
			{
				memory_id: 'relief_caua_satiety_23_caua',
				agent_id: 'caua',
				text: 'I finally ate at Mercado da margem after 17 hours hungry.',
				created_tick: 23
			},
			{ memory_id: 'bridge_closed_caua', agent_id: 'caua', text: 'Closed.', created_tick: 3 },
			{ memory_id: 'need_bia_energy_9_bia', agent_id: 'bia', text: 'Tired.', created_tick: 9 }
		],
		memory_evidence: [
			{
				memory_id: 'relief_caua_satiety_23_caua',
				agent_id: 'caua',
				event_id: 'relief_caua_satiety_23'
			},
			{ memory_id: 'need_caua_satiety_6_caua', agent_id: 'caua', event_id: 'need_caua_satiety_6' }
		],
		emotions: [
			{
				agent_id: 'caua',
				tick: 6,
				appraisal: 'hardship',
				source_memory_id: 'need_caua_satiety_6_caua'
			},
			{
				agent_id: 'caua',
				tick: 23,
				appraisal: 'relief',
				source_memory_id: 'relief_caua_satiety_23_caua'
			}
		]
	};
	const rows = needMemories(snapshot, 'caua');
	assert.deepEqual(
		rows.map((row) => [row.kind, row.need, row.tick, row.evidence, row.appraisal]),
		[
			['relief', 'satiety', 23, ['relief_caua_satiety_23'], 'relief'],
			['need', 'satiety', 6, ['need_caua_satiety_6'], 'hardship']
		]
	);
	assert.deepEqual(needMemories({}, 'caua'), []);
});

test('block events reach the residents who see them; relief events their agent', () => {
	const events = [
		{
			tick: 3,
			event_id: 'bridge_closed',
			kind: 'block',
			payload: { x: 6, y: 2, visible_to: ['caua'] }
		},
		{ tick: 23, event_id: 'relief_caua_satiety_23', kind: 'relief', payload: { agent: 'caua' } }
	];
	assert.deepEqual(
		residentWorldEvents(events, 'caua', 24).map((event) => event.event_id),
		['relief_caua_satiety_23', 'bridge_closed']
	);
	assert.deepEqual(residentWorldEvents(events, 'bia', 24), []);
});
