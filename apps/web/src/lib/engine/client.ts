import { browser } from '$app/env';
import { PUBLIC_PYTHON_WS_URL, PUBLIC_RUST_WS_URL } from '$app/env/public';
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
	return value === 'receipt' || value === 'rumor';
}

export function engineLabel(engine: EngineId): string {
	return engine === 'python' ? 'Python' : 'Rust';
}

export function findSpec(engine: EngineId, runId: string): RunSpec | undefined {
	return RUN_SPECS.find((spec) => spec.engine === engine && spec.runId === runId);
}

export interface LiveRunInfo {
	branch: Branch;
	engine: EngineId;
	suffix: string;
}

export function liveRunId(branch: Branch, engine: EngineId, suffix: string): string {
	return `live-${branch}-${engine === 'python' ? 'py' : 'rs'}-${suffix}`;
}

export function parseLiveRunId(runId: string): LiveRunInfo | null {
	const match = /^live-(receipt|rumor)-(py|rs)-([a-z0-9]+)$/.exec(runId);
	if (!match) return null;
	return {
		branch: match[1] as Branch,
		engine: match[2] === 'py' ? 'python' : 'rust',
		suffix: match[3]
	};
}

export function livePairSpecs(branch: Branch, suffix: string): RunSpec[] {
	return [
		{ engine: 'python', runId: liveRunId(branch, 'python', suffix), branch },
		{ engine: 'rust', runId: liveRunId(branch, 'rust', suffix), branch }
	];
}

export function extrasForSelection(runId: string): RunSpec[] {
	const parsed = parseLiveRunId(runId);
	return parsed ? livePairSpecs(parsed.branch, parsed.suffix) : [];
}

export function pairSpec(spec: RunSpec): RunSpec {
	const other: EngineId = spec.engine === 'python' ? 'rust' : 'python';
	const live = parseLiveRunId(spec.runId);
	if (live) {
		return {
			engine: other,
			runId: liveRunId(live.branch, other, live.suffix),
			branch: live.branch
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

export async function createLivePair(branch: Branch): Promise<RunSpec[]> {
	const suffix = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 5)}`;
	const specs = livePairSpecs(branch, suffix);
	await Promise.all(
		specs.map(async (spec) => {
			await apiPost<RunView>(spec.engine, 'runs', {
				version: 1,
				run_id: spec.runId,
				scenario: 'forgotten-debt',
				branch: spec.branch
			});
			await apiPost(spec.engine, `runs/${spec.runId}/agents/carlos/model-profile`, {
				version: 1,
				run_id: spec.runId,
				agent_id: 'carlos',
				provider: 'local-policy-v1',
				model: 'local-policy-v1',
				mode: 'live',
				cassette_id: null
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
	const fallback = `ws://${window.location.hostname}:${engine === 'python' ? 8101 : 8102}`;
	return (configured || fallback).replace(/\/+$/, '');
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
