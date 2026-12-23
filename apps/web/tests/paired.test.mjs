import assert from 'node:assert/strict';
import test from 'node:test';
import {
	advanceBody,
	advanceSide,
	applyOutcomes,
	deriveSync,
	firstDivergentTick,
	formatMicros,
	imbalance,
	loadPending,
	mergeOwnership,
	newPending,
	pairKey,
	planStep,
	replyRecords,
	savePending,
	stepFinished
} from '../src/lib/engine/paired.ts';

/** In-memory engine with the same advance contract as the real ones. */
function fakeEngine(lastTick = 10) {
	const runs = new Map();
	return {
		runs,
		run(runId) {
			if (!runs.has(runId)) runs.set(runId, { tick: 0, receipts: new Map(), commits: [] });
			return runs.get(runId);
		},
		advance(runId, body) {
			const run = this.run(runId);
			const stored = run.receipts.get(body.request_id);
			if (stored) {
				if (stored.until !== body.until_tick || stored.expected !== body.expected_tick) {
					return { ok: false, status: 409, body: null, message: 'conflict' };
				}
				return { ok: true, status: 200, body: stored.view, message: '' };
			}
			if (body.expected_tick !== run.tick || body.until_tick > lastTick) {
				return { ok: false, status: 409, body: null, message: 'stale' };
			}
			const from = run.tick;
			while (run.tick < body.until_tick) {
				run.tick += 1;
				run.commits.push(run.tick);
			}
			const view = {
				current_tick: run.tick,
				last_tick: lastTick,
				advance: {
					request_id: body.request_id,
					expected_tick: body.expected_tick,
					from_tick: from,
					until_tick: body.until_tick
				}
			};
			run.receipts.set(body.request_id, {
				until: body.until_tick,
				expected: body.expected_tick,
				view
			});
			return { ok: true, status: 200, body: view, message: '' };
		},
		state(runId) {
			const run = this.run(runId);
			return {
				ok: true,
				status: 200,
				body: { current_tick: run.tick, last_tick: lastTick },
				message: ''
			};
		}
	};
}

function transportFor(engines, { loseResponse = new Set(), down = new Set() } = {}) {
	return {
		async advance(side, runId, body) {
			if (down.has(side)) return { ok: false, status: 503, body: null, message: 'down' };
			const result = engines[side].advance(runId, body);
			if (loseResponse.has(side)) {
				loseResponse.delete(side);
				return { ok: false, status: 0, body: null, message: 'network error' };
			}
			return result;
		},
		async state(side, runId) {
			return engines[side].state(runId);
		}
	};
}

function memoryStore() {
	const data = new Map();
	return {
		data,
		getItem: (key) => (data.has(key) ? data.get(key) : null),
		setItem: (key, value) => data.set(key, value),
		removeItem: (key) => data.delete(key)
	};
}

const REF = { python: 'live-receipt-py-x', rust: 'live-receipt-rs-x' };

test('advance body uses a per-target request id and tick guard', () => {
	assert.deepEqual(advanceBody('run-a', 4), {
		version: 1,
		run_id: 'run-a',
		until_tick: 4,
		request_id: 'pair-t4',
		expected_tick: 3
	});
	assert.equal(pairKey(REF), 'live-receipt-py-x|live-receipt-rs-x');
});

test('planStep advances both, resumes only the lagging side, and stops at the end', () => {
	assert.deepEqual(planStep({ python: 2, rust: 2 }, 10, null), {
		target: 3,
		sides: ['python', 'rust'],
		resume: false
	});
	assert.deepEqual(planStep({ python: 4, rust: 2 }, 10, null), {
		target: 3,
		sides: ['rust'],
		resume: true
	});
	assert.equal(planStep({ python: 10, rust: 10 }, 10, null), null);
	const pending = { version: 1, key: 'k', target: 5, sides: { python: 'done', rust: 'pending' } };
	assert.deepEqual(planStep({ python: 5, rust: 4 }, 10, pending), {
		target: 5,
		sides: ['rust'],
		resume: true
	});
});

test('a lost response is recovered after reload without a double advance', async () => {
	const engines = { python: fakeEngine(), rust: fakeEngine() };
	const store = memoryStore();
	const key = pairKey(REF);

	// Step 1: Python commits but the browser never reads the response.
	const plan = planStep({ python: 0, rust: 0 }, 10, null);
	let pending = newPending(key, plan);
	savePending(store, pending, key);
	const lossy = transportFor(engines, { loseResponse: new Set(['python']) });
	const outcomes = await Promise.all(
		plan.sides.map((side) => advanceSide(lossy, side, REF[side], plan.target, 0))
	);
	assert.equal(outcomes.find((item) => item.side === 'python').kind, 'failed');
	pending = applyOutcomes(pending, outcomes);
	savePending(store, pending, key);
	assert.equal(stepFinished(pending), false);
	assert.equal(engines.python.run(REF.python).tick, 1, 'server committed before the loss');

	// "Reload": state comes back from storage and the same request is retried.
	const restored = loadPending(store, key);
	assert.deepEqual(restored.sides, { python: 'pending', rust: 'done' });
	const resume = planStep({ python: 1, rust: 1 }, 10, restored);
	assert.deepEqual(resume.sides, ['python']);
	const retry = await advanceSide(transportFor(engines), 'python', REF.python, resume.target, 1);
	assert.equal(retry.kind, 'done');
	assert.equal(retry.replayed, true);
	assert.equal(retry.receipt.from_tick, 0);
	const finished = applyOutcomes(restored, [retry]);
	assert.equal(stepFinished(finished), true);
	savePending(store, finished, key);
	assert.equal(loadPending(store, key), null);
	assert.deepEqual(engines.python.run(REF.python).commits, [1]);
	assert.deepEqual(engines.rust.run(REF.rust).commits, [1]);
});

test('a failing side is reported and a stale guard is reconciled from state', async () => {
	const engines = { python: fakeEngine(), rust: fakeEngine() };
	const down = await advanceSide(
		transportFor(engines, { down: new Set(['rust']) }),
		'rust',
		REF.rust,
		1,
		0
	);
	assert.deepEqual(down, { side: 'rust', kind: 'failed', status: 503, message: 'down' });
	// Someone else advanced Python to 2: a new request for target 1 is stale but done.
	engines.python.advance(REF.python, { request_id: 'other', until_tick: 2, expected_tick: 0 });
	const stale = await advanceSide(transportFor(engines), 'python', REF.python, 1, 0);
	assert.equal(stale.kind, 'done');
	assert.equal(stale.receipt, null);
	// A side that fell behind its guard is reported as behind, not done.
	engines.rust.advance(REF.rust, { request_id: 'x', until_tick: 1, expected_tick: 0 });
	const behind = await advanceSide(transportFor(engines), 'rust', REF.rust, 3, 0);
	assert.deepEqual(behind, { side: 'rust', kind: 'behind', tick: 1 });
});

test('sync state reports lagging, failures, divergence and completion', () => {
	assert.deepEqual(deriveSync({ python: 3, rust: 3 }, 10, {}, null, null), {
		kind: 'synced',
		side: null,
		tick: 3
	});
	assert.deepEqual(deriveSync({ python: 3, rust: 2 }, 10, {}, null, null), {
		kind: 'lagging',
		side: 'rust',
		tick: 2
	});
	assert.equal(deriveSync({ python: 3, rust: 3 }, 10, { python: 'x' }, null, null).kind, 'failed');
	assert.deepEqual(deriveSync({ python: 4, rust: 4 }, 10, {}, 2, null), {
		kind: 'diverged',
		side: null,
		tick: 2
	});
	assert.equal(deriveSync({ python: 10, rust: 10 }, 10, {}, null, null).kind, 'complete');
	assert.equal(deriveSync({ python: 1, rust: 1 }, 10, {}, null, 'recovering').kind, 'recovering');
});

test('first divergent tick ignores ticks one side has not reached', () => {
	assert.equal(firstDivergentTick(['a', 'b', 'c'], ['a', 'b', 'x']), 2);
	assert.equal(firstDivergentTick(['a', 'b'], ['a', 'b', 'c']), null);
	assert.equal(firstDivergentTick(['a', null, 'c'], ['a', 'z', 'c']), null);
});

test('imbalance summarizes both engines and their ratio', () => {
	const view = (engine, durations, summary) => ({
		engine,
		unit: 'us',
		ticks: durations.map((duration_us, index) => ({ tick: index + 1, duration_us })),
		summary
	});
	const result = imbalance(
		view('python', [300, 100], {
			count: 2,
			total_us: 400,
			median_us: 100,
			p95_us: 300,
			max_us: 300
		}),
		view('rust', [50], { count: 1, total_us: 50, median_us: 50, p95_us: 50, max_us: 50 })
	);
	assert.equal(result.medianRatio, 2);
	assert.equal(result.p95Ratio, 6);
	assert.equal(result.slower, 'python');
	assert.deepEqual(result.perTick, [
		{ tick: 1, python: 300, rust: 50 },
		{ tick: 2, python: 100, rust: null }
	]);
	assert.equal(imbalance(null, null).medianRatio, null);
	assert.equal(formatMicros(950), '950 µs');
	assert.equal(formatMicros(12_345), '12.3 ms');
	assert.equal(formatMicros(null), '—');
});

test('ownership rows merge both engines and flag mismatches', () => {
	const resident = (agent_id, owner, extra = {}) => ({
		agent_id,
		owner,
		controller: null,
		claimed_tick: null,
		provider: null,
		model: null,
		mode: null,
		...extra
	});
	const python = {
		tick: 3,
		counts: { human: 1, model: 1, policy: 1 },
		residents: [
			resident('carlos', 'human', { controller: 'lab-operator', claimed_tick: 2 }),
			resident('joao', 'model', { provider: 'local-policy-v1' }),
			resident('maria', 'policy')
		]
	};
	const rust = {
		...python,
		residents: [...python.residents.slice(0, 2), resident('maria', 'model')]
	};
	const rows = mergeOwnership(python, rust);
	assert.deepEqual(
		rows.map((row) => [row.agentId, row.python.owner, row.match]),
		[
			['carlos', 'human', true],
			['joao', 'model', true],
			['maria', 'policy', false]
		]
	);
});

test('reply records expose awaiting and unanswered outcomes', () => {
	const records = replyRecords([
		{ kind: 'message', payload: { id: 'ask' } },
		{
			kind: 'reply_awaiting',
			payload: {
				id: 'await_ask_carlos',
				tick: 3,
				responder: 'carlos',
				asker: 'maria',
				outcome: 'awaiting'
			}
		},
		{
			kind: 'reply_outcome',
			payload: {
				id: 'outcome_ask_carlos',
				tick: 4,
				responder: 'carlos',
				asker: 'maria',
				outcome: 'unanswered'
			}
		}
	]);
	assert.deepEqual(
		records.map((record) => [record.kind, record.tick, record.outcome]),
		[
			['reply_awaiting', 3, 'awaiting'],
			['reply_outcome', 4, 'unanswered']
		]
	);
});

test('pending storage rejects foreign or malformed entries', () => {
	const store = memoryStore();
	store.setItem('anga.pair.pending.k', '{bad');
	assert.equal(loadPending(store, 'k'), null);
	store.setItem('anga.pair.pending.k', JSON.stringify({ version: 1, key: 'other', target: 2 }));
	assert.equal(loadPending(store, 'k'), null);
});
