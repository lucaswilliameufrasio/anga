/**
 * Paired session logic: drive a Python run and a Rust run as one pair.
 *
 * Pure and framework-free so `node --test` can exercise it directly. The Svelte
 * view supplies a transport bound to the BFF. Every pair step advances one tick
 * with a deterministic `request_id` (`pair-t<target>`, scoped per run by the
 * engine) and `expected_tick: target - 1`, so retrying after a lost response,
 * a reload or a reconnect replays the stored result instead of advancing twice.
 */

export type Side = 'python' | 'rust';
export const SIDES: readonly Side[] = ['python', 'rust'];

export interface PairRef {
	python: string;
	rust: string;
}

export type SideProgress = 'pending' | 'done';

export interface PendingStep {
	version: 1;
	key: string;
	target: number;
	sides: Record<Side, SideProgress>;
}

export interface StepPlan {
	target: number;
	sides: Side[];
	resume: boolean;
}

export interface AdvanceReceipt {
	request_id: string | null;
	expected_tick: number | null;
	from_tick: number;
	until_tick: number;
}

export type SideOutcome =
	| { side: Side; kind: 'done'; tick: number; receipt: AdvanceReceipt | null; replayed: boolean }
	| { side: Side; kind: 'behind'; tick: number }
	| { side: Side; kind: 'failed'; status: number; message: string };

export interface TransportResult<T> {
	ok: boolean;
	status: number;
	body: T | null;
	message: string;
}

export interface AdvanceView {
	current_tick: number;
	last_tick: number;
	advance?: AdvanceReceipt;
}

export interface PairTransport {
	advance(
		side: Side,
		runId: string,
		body: Record<string, unknown>
	): Promise<TransportResult<AdvanceView>>;
	state(side: Side, runId: string): Promise<TransportResult<AdvanceView>>;
}

export type SyncKind =
	'idle' | 'synced' | 'stepping' | 'recovering' | 'lagging' | 'failed' | 'diverged' | 'complete';

export interface SyncState {
	kind: SyncKind;
	side: Side | null;
	tick: number | null;
}

export function pairKey(ref: PairRef): string {
	return `${ref.python}|${ref.rust}`;
}

export function requestIdFor(target: number): string {
	return `pair-t${target}`;
}

export function advanceBody(runId: string, target: number): Record<string, unknown> {
	return {
		version: 1,
		run_id: runId,
		until_tick: target,
		request_id: requestIdFor(target),
		expected_tick: target - 1
	};
}

export function newPending(key: string, plan: StepPlan): PendingStep {
	return {
		version: 1,
		key,
		target: plan.target,
		sides: {
			python: plan.sides.includes('python') ? 'pending' : 'done',
			rust: plan.sides.includes('rust') ? 'pending' : 'done'
		}
	};
}

/**
 * Decide the next one-tick step. A stored pending step always wins so a reload
 * resumes exactly the request it interrupted. When the two runs disagree, only
 * the lagging side is advanced, one tick at a time, until they meet.
 */
export function planStep(
	ticks: Record<Side, number>,
	lastTick: number,
	pending: PendingStep | null
): StepPlan | null {
	if (pending) {
		const sides = SIDES.filter((side) => pending.sides[side] !== 'done');
		if (sides.length > 0) return { target: pending.target, sides, resume: true };
	}
	const low = Math.min(ticks.python, ticks.rust);
	const high = Math.max(ticks.python, ticks.rust);
	if (low !== high) {
		return {
			target: low + 1,
			sides: SIDES.filter((side) => ticks[side] === low),
			resume: true
		};
	}
	if (low >= lastTick) return null;
	return { target: low + 1, sides: [...SIDES], resume: false };
}

/** Advance one side with its idempotent request and classify the result. */
export async function advanceSide(
	transport: PairTransport,
	side: Side,
	runId: string,
	target: number,
	tickBefore: number | null
): Promise<SideOutcome> {
	const result = await transport.advance(side, runId, advanceBody(runId, target));
	if (result.ok && result.body) {
		const receipt = result.body.advance ?? null;
		return {
			side,
			kind: 'done',
			tick: result.body.current_tick,
			receipt,
			// A replayed receipt started from a tick older than the one we saw.
			replayed: receipt !== null && tickBefore !== null && receipt.from_tick < tickBefore
		};
	}
	if (result.status === 409) {
		// Stale guard or conflicting reuse: read the run instead of guessing.
		const state = await transport.state(side, runId);
		if (state.ok && state.body) {
			if (state.body.current_tick >= target) {
				return {
					side,
					kind: 'done',
					tick: state.body.current_tick,
					receipt: null,
					replayed: false
				};
			}
			return { side, kind: 'behind', tick: state.body.current_tick };
		}
		return { side, kind: 'failed', status: state.status, message: state.message };
	}
	return { side, kind: 'failed', status: result.status, message: result.message };
}

export function applyOutcomes(pending: PendingStep, outcomes: SideOutcome[]): PendingStep {
	const sides = { ...pending.sides };
	for (const outcome of outcomes) {
		if (outcome.kind === 'done') sides[outcome.side] = 'done';
	}
	return { ...pending, sides };
}

export function stepFinished(pending: PendingStep): boolean {
	return SIDES.every((side) => pending.sides[side] === 'done');
}

/** First tick whose digests differ, comparing only ticks both sides have. */
export function firstDivergentTick(
	python: Array<string | null>,
	rust: Array<string | null>
): number | null {
	const limit = Math.min(python.length, rust.length);
	for (let tick = 0; tick < limit; tick += 1) {
		const left = python[tick];
		const right = rust[tick];
		if (left && right && left !== right) return tick;
	}
	return null;
}

export function deriveSync(
	ticks: Record<Side, number> | null,
	lastTick: number,
	failures: Partial<Record<Side, string>>,
	divergentTick: number | null,
	busy: 'stepping' | 'recovering' | null
): SyncState {
	if (divergentTick !== null) return { kind: 'diverged', side: null, tick: divergentTick };
	if (busy) return { kind: busy, side: null, tick: null };
	const failed = SIDES.find((side) => failures[side]);
	if (failed) return { kind: 'failed', side: failed, tick: ticks ? ticks[failed] : null };
	if (!ticks) return { kind: 'idle', side: null, tick: null };
	if (ticks.python !== ticks.rust) {
		const side: Side = ticks.python < ticks.rust ? 'python' : 'rust';
		return { kind: 'lagging', side, tick: ticks[side] };
	}
	if (ticks.python >= lastTick) return { kind: 'complete', side: null, tick: ticks.python };
	return { kind: 'synced', side: null, tick: ticks.python };
}

export interface TimingSummary {
	count: number;
	total_us: number;
	median_us: number | null;
	p95_us: number | null;
	max_us: number | null;
}

export interface TimingsView {
	engine: string;
	unit: string;
	ticks: Array<{ tick: number; duration_us: number }>;
	summary: TimingSummary;
}

export interface Imbalance {
	python: TimingSummary;
	rust: TimingSummary;
	medianRatio: number | null;
	p95Ratio: number | null;
	maxRatio: number | null;
	perTick: Array<{ tick: number; python: number | null; rust: number | null }>;
	slower: Side | null;
}

const EMPTY_SUMMARY: TimingSummary = {
	count: 0,
	total_us: 0,
	median_us: null,
	p95_us: null,
	max_us: null
};

export function ratio(numerator: number | null, denominator: number | null): number | null {
	if (numerator === null || denominator === null || denominator === 0) return null;
	return Math.round((numerator / denominator) * 1000) / 1000;
}

/**
 * Worker imbalance from wall-clock telemetry. Never feeds parity: two runs with
 * identical digests can have any timing ratio.
 */
export function imbalance(python: TimingsView | null, rust: TimingsView | null): Imbalance {
	const py = python?.summary ?? EMPTY_SUMMARY;
	const rs = rust?.summary ?? EMPTY_SUMMARY;
	const ticks = new Map<number, { python: number | null; rust: number | null }>();
	for (const item of python?.ticks ?? []) {
		ticks.set(item.tick, { python: item.duration_us, rust: null });
	}
	for (const item of rust?.ticks ?? []) {
		const row = ticks.get(item.tick) ?? { python: null, rust: null };
		row.rust = item.duration_us;
		ticks.set(item.tick, row);
	}
	const medianRatio = ratio(py.median_us, rs.median_us);
	return {
		python: py,
		rust: rs,
		medianRatio,
		p95Ratio: ratio(py.p95_us, rs.p95_us),
		maxRatio: ratio(py.max_us, rs.max_us),
		perTick: [...ticks.entries()]
			.sort((left, right) => left[0] - right[0])
			.map(([tick, row]) => ({ tick, ...row })),
		slower: medianRatio === null || medianRatio === 1 ? null : medianRatio > 1 ? 'python' : 'rust'
	};
}

export type Owner = 'human' | 'model' | 'policy';

export interface OwnershipResident {
	agent_id: string;
	owner: Owner;
	controller: string | null;
	claimed_tick: number | null;
	provider: string | null;
	model: string | null;
	mode: string | null;
}

export interface OwnershipView {
	tick: number;
	residents: OwnershipResident[];
	counts: Record<Owner, number>;
}

export interface OwnershipRow {
	agentId: string;
	python: OwnershipResident | null;
	rust: OwnershipResident | null;
	match: boolean;
}

export function mergeOwnership(
	python: OwnershipView | null,
	rust: OwnershipView | null
): OwnershipRow[] {
	const ids = new Set<string>();
	for (const view of [python, rust]) {
		for (const resident of view?.residents ?? []) ids.add(resident.agent_id);
	}
	return [...ids].sort().map((agentId) => {
		const left = python?.residents.find((item) => item.agent_id === agentId) ?? null;
		const right = rust?.residents.find((item) => item.agent_id === agentId) ?? null;
		return {
			agentId,
			python: left,
			rust: right,
			match:
				left !== null &&
				right !== null &&
				left.owner === right.owner &&
				left.controller === right.controller &&
				left.provider === right.provider
		};
	});
}

export interface ReplyRecord {
	id: string;
	kind: 'reply_awaiting' | 'reply_outcome';
	tick: number;
	responder: string;
	asker: string;
	outcome: string;
}

function text(value: unknown): string {
	return typeof value === 'string' ? value : '';
}

/** Awaiting/unanswered reply records for human-owned residents in a snapshot. */
export function replyRecords(events: Array<{ kind: string; payload: unknown }>): ReplyRecord[] {
	const records: ReplyRecord[] = [];
	for (const event of events) {
		if (event.kind !== 'reply_awaiting' && event.kind !== 'reply_outcome') continue;
		const payload = event.payload as Record<string, unknown> | null;
		if (!payload || typeof payload.id !== 'string') continue;
		records.push({
			id: payload.id,
			kind: event.kind,
			tick: Number(payload.tick),
			responder: text(payload.responder),
			asker: text(payload.asker),
			outcome: text(payload.outcome)
		});
	}
	return records;
}

export const PENDING_PREFIX = 'anga.pair.pending.';
export const LAST_PAIR_KEY = 'anga.pair.last';

interface KeyValueStore {
	getItem(key: string): string | null;
	setItem(key: string, value: string): void;
	removeItem(key: string): void;
}

export function loadPending(store: KeyValueStore, key: string): PendingStep | null {
	try {
		const raw = store.getItem(PENDING_PREFIX + key);
		if (!raw) return null;
		const parsed = JSON.parse(raw) as PendingStep;
		if (
			parsed?.version !== 1 ||
			parsed.key !== key ||
			!Number.isInteger(parsed.target) ||
			parsed.target < 1
		) {
			return null;
		}
		return parsed;
	} catch {
		return null;
	}
}

export function savePending(store: KeyValueStore, pending: PendingStep | null, key: string): void {
	try {
		if (pending && !stepFinished(pending)) {
			store.setItem(PENDING_PREFIX + key, JSON.stringify(pending));
		} else {
			store.removeItem(PENDING_PREFIX + key);
		}
	} catch {
		// Storage can be unavailable (private mode); idempotent requests still protect the run.
	}
}

export function formatMicros(value: number | null): string {
	if (value === null) return '—';
	if (value >= 1000) return `${(value / 1000).toFixed(value >= 100_000 ? 0 : 1)} ms`;
	return `${value} µs`;
}
