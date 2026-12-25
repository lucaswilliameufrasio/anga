import { browser } from '$app/env';
import { PUBLIC_PYTHON_WS_URL, PUBLIC_RUST_WS_URL } from '$app/env/public';
import { scenarioSpec } from '#lib/data/scenarios';
import type {
	Branch,
	CheckpointResponse,
	EngineId,
	RunView,
	StreamEntry,
	StreamResponse,
	StreamWireFrame
} from './types';

export interface RunSpec {
	engine: EngineId;
	runId: string;
	branch: Branch;
	scenario?: string;
}

export const RUN_SPECS: RunSpec[] = [
	{ engine: 'python', runId: 'fd-receipt-py', branch: 'receipt' },
	{ engine: 'rust', runId: 'fd-receipt-rs', branch: 'receipt' },
	{ engine: 'python', runId: 'fd-rumor-py', branch: 'rumor' },
	{ engine: 'rust', runId: 'fd-rumor-rs', branch: 'rumor' }
];

export const DEFAULT_SPEC: RunSpec = RUN_SPECS[0];

export function isEngineId(value: string | null | undefined): value is EngineId {
	return value === 'python' || value === 'rust';
}

export function isBranch(value: string | null | undefined): value is Branch {
	return typeof value === 'string' && /^[a-z0-9][a-z0-9-]{0,31}$/.test(value);
}

export function engineLabel(engine: EngineId): string {
	return engine === 'python' ? 'Python' : 'Rust';
}

export function findSpec(engine: EngineId, runId: string): RunSpec | undefined {
	return RUN_SPECS.find((spec) => spec.engine === engine && spec.runId === runId);
}

export type PairKind = 'live' | 'fork';

export interface PairRunInfo {
	kind: PairKind;
	branch: Branch;
	engine: EngineId;
	suffix: string;
}

export function pairRunId(
	kind: PairKind,
	branch: Branch,
	engine: EngineId,
	suffix: string
): string {
	return `${kind}-${branch}-${engine === 'python' ? 'py' : 'rs'}-${suffix}`;
}

export function parsePairRunId(runId: string): PairRunInfo | null {
	const match = /^(live|fork)-([a-z0-9]+(?:-[a-z0-9]+)*)-(py|rs)-([a-z0-9]+)$/.exec(runId);
	if (!match) return null;
	return {
		kind: match[1] as PairKind,
		branch: match[2],
		engine: match[3] === 'py' ? 'python' : 'rust',
		suffix: match[4]
	};
}

export function pairRunSpecs(
	kind: PairKind,
	branch: Branch,
	suffix: string,
	scenario?: string
): RunSpec[] {
	return [
		{
			engine: 'python',
			runId: pairRunId(kind, branch, 'python', suffix),
			branch,
			scenario
		},
		{ engine: 'rust', runId: pairRunId(kind, branch, 'rust', suffix), branch, scenario }
	];
}

export function extrasForSelection(runId: string): RunSpec[] {
	const parsed = parsePairRunId(runId);
	return parsed ? pairRunSpecs(parsed.kind, parsed.branch, parsed.suffix) : [];
}

export function pairSpec(spec: RunSpec): RunSpec {
	const other: EngineId = spec.engine === 'python' ? 'rust' : 'python';
	const pair = parsePairRunId(spec.runId);
	if (pair) {
		return {
			engine: other,
			runId: pairRunId(pair.kind, pair.branch, other, pair.suffix),
			branch: pair.branch
		};
	}
	return (
		RUN_SPECS.find(
			(candidate) => candidate.engine === other && candidate.branch === spec.branch
		) ?? {
			...spec,
			engine: other
		}
	);
}

export class EngineError extends Error {
	status: number;
	engine: EngineId;
	unavailable: boolean;

	constructor(engine: EngineId, status: number, message: string) {
		super(message);
		this.name = 'EngineError';
		this.engine = engine;
		this.status = status;
		this.unavailable = status === 0 || status >= 500;
	}
}

export async function apiPost<T>(
	engine: EngineId,
	path: string,
	body: Record<string, unknown>
): Promise<T> {
	let response: Response;
	try {
		response = await fetch(`/api/engine/${engine}/${path}`, {
			method: 'POST',
			headers: { 'content-type': 'application/json' },
			body: JSON.stringify(body)
		});
	} catch {
		throw new EngineError(engine, 0, 'network error');
	}
	const text = await response.text();
	if (!response.ok) {
		throw new EngineError(engine, response.status, text.slice(0, 200));
	}
	if (!text) {
		return undefined as T;
	}
	const parsed: unknown = JSON.parse(text);
	return parsed as T;
}

export async function loadRunState(engine: EngineId, runId: string): Promise<RunView | null> {
	try {
		return await apiPost<RunView>(engine, `runs/${encodeURIComponent(runId)}/state`, {
			version: 1,
			run_id: runId
		});
	} catch (error) {
		if (error instanceof EngineError && error.status === 404) {
			return null;
		}
		throw error;
	}
}

export async function loadCheckpoints(
	engine: EngineId,
	runId: string,
	throughTick: number
): Promise<Array<CheckpointResponse | null>> {
	const ticks = Array.from({ length: Math.max(0, throughTick) + 1 }, (_, index) => index);
	return Promise.all(
		ticks.map(async (tick) => {
			try {
				return await apiPost<CheckpointResponse>(
					engine,
					`runs/${encodeURIComponent(runId)}/checkpoints/query`,
					{ version: 1, run_id: runId, tick }
				);
			} catch (error) {
				if (error instanceof EngineError && error.status === 404) {
					return null;
				}
				throw error;
			}
		})
	);
}

export async function ensureDemoRuns(): Promise<void> {
	await Promise.all(
		RUN_SPECS.map(async (spec) => {
			let state = await loadRunState(spec.engine, spec.runId);
			if (!state) {
				state = await apiPost<RunView>(spec.engine, 'runs', {
					version: 1,
					run_id: spec.runId,
					scenario: 'forgotten-debt',
					branch: spec.branch
				});
			}
			await apiPost(spec.engine, `runs/${spec.runId}/agents/carlos/model-profile`, {
				version: 1,
				run_id: spec.runId,
				agent_id: 'carlos',
				provider: 'local-policy-v1',
				model: 'local-policy-v1',
				mode: 'live',
				cassette_id: null
			});
			if (state.current_tick < state.last_tick) {
				await apiPost<RunView>(spec.engine, `runs/${spec.runId}/advance`, {
					version: 1,
					run_id: spec.runId,
					until_tick: state.last_tick
				});
			}
		})
	);
}

export async function createLivePair(
	scenarioId: string,
	branch: Branch,
	disabledSubsystems: string[] = [],
	embedding: Record<string, unknown> | null = null
): Promise<RunSpec[]> {
	const scenario = scenarioSpec(scenarioId);
	const suffix = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 5)}`;
	const specs = pairRunSpecs('live', branch, suffix, scenario.id);
	const disabled = disabledSubsystems.filter((name) => scenario.subsystems?.includes(name));
	await Promise.all(
		specs.map(async (spec) => {
			await apiPost<RunView>(spec.engine, 'runs', {
				version: 1,
				run_id: spec.runId,
				scenario: scenario.id,
				branch: spec.branch,
				...(disabled.length > 0 ? { disabled_subsystems: disabled } : {}),
				...(embedding ? { embedding } : {})
			});
			await apiPost(
				spec.engine,
				`runs/${spec.runId}/agents/${scenario.responderAgentId}/model-profile`,
				{
					version: 1,
					run_id: spec.runId,
					agent_id: scenario.responderAgentId,
					provider: 'local-policy-v1',
					model: 'local-policy-v1',
					mode: 'live',
					cassette_id: null
				}
			);
		})
	);
	return specs;
}

export interface ForkParents {
	python: string;
	rust: string;
}

export async function createForkPair(
	branch: Branch,
	parents: ForkParents,
	tick: number,
	scenarioId?: string
): Promise<RunSpec[]> {
	const suffix = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 5)}`;
	const specs = pairRunSpecs('fork', branch, suffix, scenarioId);
	await Promise.all(
		specs.map(async (spec) => {
			const parentRunId = spec.engine === 'python' ? parents.python : parents.rust;
			await apiPost<RunView>(spec.engine, `runs/${encodeURIComponent(parentRunId)}/fork`, {
				version: 1,
				run_id: parentRunId,
				fork_run_id: spec.runId,
				tick,
				branch: spec.branch
			});
		})
	);
	return specs;
}

export interface RunLoad {
	spec: RunSpec;
	state: RunView | null;
	checkpoints: Array<CheckpointResponse | null>;
	error: EngineError | null;
}

export async function loadAllRuns(extraSpecs: RunSpec[] = []): Promise<RunLoad[]> {
	const specs = [...RUN_SPECS];
	for (const extra of extraSpecs) {
		if (!specs.some((spec) => spec.engine === extra.engine && spec.runId === extra.runId)) {
			specs.push(extra);
		}
	}
	return Promise.all(
		specs.map(async (spec): Promise<RunLoad> => {
			try {
				const state = await loadRunState(spec.engine, spec.runId);
				if (!state) {
					return { spec, state: null, checkpoints: [], error: null };
				}
				const checkpoints = await loadCheckpoints(spec.engine, spec.runId, state.current_tick);
				return { spec, state, checkpoints, error: null };
			} catch (error) {
				return {
					spec,
					state: null,
					checkpoints: [],
					error:
						error instanceof EngineError ? error : new EngineError(spec.engine, 500, String(error))
				};
			}
		})
	);
}

export async function loadStream(
	engine: EngineId,
	runId: string,
	afterSeq = 0,
	limit = 100
): Promise<StreamResponse> {
	return apiPost<StreamResponse>(engine, `runs/${encodeURIComponent(runId)}/stream`, {
		version: 1,
		run_id: runId,
		after_seq: afterSeq,
		limit
	});
}

export type StreamStatus = 'connecting' | 'connected' | 'reconnecting' | 'disconnected';

export function streamBaseUrl(engine: EngineId): string {
	if (!browser) return '';
	const configured = engine === 'python' ? PUBLIC_PYTHON_WS_URL : PUBLIC_RUST_WS_URL;
	if (configured) return configured.replace(/\/+$/, '');
	const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
	return `${protocol}//${window.location.host}/api/ws/${engine}`;
}

export interface StreamHandlers {
	onStatus?: (status: StreamStatus) => void;
	onEntries?: (entries: StreamEntry[], frame: StreamWireFrame) => void;
}

export function subscribeStream(
	engine: EngineId,
	runId: string,
	initialAfterSeq: number,
	handlers: StreamHandlers
): () => void {
	if (!browser) return () => {};
	let socket: WebSocket | undefined;
	let timer: ReturnType<typeof setTimeout> | undefined;
	let closed = false;
	let cursor = initialAfterSeq;
	let attempt = 0;

	const connect = () => {
		handlers.onStatus?.(attempt > 0 ? 'reconnecting' : 'connecting');
		const url = `${streamBaseUrl(engine)}/runs/${encodeURIComponent(runId)}/stream/ws?after_seq=${cursor}`;
		socket = new WebSocket(url);
		socket.onopen = () => {
			attempt = 0;
			handlers.onStatus?.('connected');
		};
		socket.onmessage = (event) => {
			if (typeof event.data !== 'string' || event.data === 'pong') return;
			let frame: StreamWireFrame;
			try {
				const parsed: unknown = JSON.parse(event.data);
				frame = parsed as StreamWireFrame;
			} catch {
				return;
			}
			if (frame.type === 'entries') {
				if (typeof frame.next_seq === 'number') {
					cursor = frame.next_seq;
				}
				handlers.onEntries?.(frame.entries ?? [], frame);
			}
		};
		socket.onerror = () => {
			// onclose handles reconnection.
		};
		socket.onclose = (event) => {
			if (closed) return;
			if (event.code === 4404 || event.code === 4400) {
				handlers.onStatus?.('disconnected');
				return;
			}
			attempt += 1;
			handlers.onStatus?.('reconnecting');
			timer = setTimeout(connect, Math.min(5000, 800 * attempt));
		};
	};

	connect();
	return () => {
		closed = true;
		if (timer) clearTimeout(timer);
		socket?.close();
	};
}

export type WorldBranch = string;
export type WorldScenarioId = 'quay-days' | 'footbridge';

/**
 * Scenarios shown on /world: each compares exactly two branches. The run id
 * prefix keeps the demo runs distinct per scenario, branch and engine.
 */
export const WORLD_SCENARIOS: Record<
	WorldScenarioId,
	{ prefix: string; branches: [WorldBranch, WorldBranch] }
> = {
	'quay-days': { prefix: 'qd', branches: ['ordinary', 'festival'] },
	footbridge: { prefix: 'fb', branches: ['open', 'closed'] }
};
export const WORLD_SCENARIO_IDS = Object.keys(WORLD_SCENARIOS) as WorldScenarioId[];
export const DEFAULT_WORLD_SCENARIO: WorldScenarioId = 'quay-days';

export function isWorldScenario(value: string | null | undefined): value is WorldScenarioId {
	return typeof value === 'string' && value in WORLD_SCENARIOS;
}

export function worldRunId(
	scenario: WorldScenarioId,
	branch: WorldBranch,
	engine: EngineId
): string {
	return `${WORLD_SCENARIOS[scenario].prefix}-${branch}-${engine === 'python' ? 'py' : 'rs'}`;
}

export function isWorldBranch(
	scenario: WorldScenarioId,
	value: string | null | undefined
): value is WorldBranch {
	return typeof value === 'string' && WORLD_SCENARIOS[scenario].branches.includes(value);
}

/** Creates (idempotently) and completes the four demo runs of a world scenario. */
export async function ensureWorldRuns(scenario: WorldScenarioId): Promise<void> {
	const engines: EngineId[] = ['python', 'rust'];
	await Promise.all(
		WORLD_SCENARIOS[scenario].branches.flatMap((branch) =>
			engines.map(async (engine) => {
				const runId = worldRunId(scenario, branch, engine);
				let state = await loadRunState(engine, runId);
				if (!state) {
					state = await apiPost<RunView>(engine, 'runs', {
						version: 1,
						run_id: runId,
						scenario,
						branch
					});
				}
				if (state.current_tick < state.last_tick) {
					await apiPost<RunView>(engine, `runs/${runId}/advance`, {
						version: 1,
						run_id: runId,
						until_tick: state.last_tick
					});
				}
			})
		)
	);
}

export async function loadCheckpoint(
	engine: EngineId,
	runId: string,
	tick: number
): Promise<CheckpointResponse | null> {
	try {
		return await apiPost<CheckpointResponse>(
			engine,
			`runs/${encodeURIComponent(runId)}/checkpoints/query`,
			{ version: 1, run_id: runId, tick }
		);
	} catch (error) {
		if (error instanceof EngineError && error.status === 404) return null;
		throw error;
	}
}
