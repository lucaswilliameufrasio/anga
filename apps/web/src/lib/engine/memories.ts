import { apiPost } from './client';
import { MAX_RANKED } from './memory-order.js';
import type { EngineId, MemoryRow } from './types';

/** The model served by the distribution's optional `embeddings` service. */
export const SEMANTIC_EMBEDDING = {
	provider: 'openai-compatible',
	model: 'bge-m3',
	dimension: 1024
} as const;

export const LEXICAL_MODEL = 'local-hash-v1';
/** Longest query typed in the Lab; the engines accept more. */
export const MAX_QUERY = 300;

export interface RankedMemory extends MemoryRow {
	similarity: number;
	recency: number;
	score: number;
}

export interface RetrieveResponse {
	embedding_model: string;
	pinned: MemoryRow[];
	memories: RankedMemory[];
}

export async function semanticSearchAvailable(): Promise<boolean> {
	try {
		const response = await fetch('/api/embeddings');
		if (!response.ok) return false;
		return ((await response.json()) as { available?: unknown }).available === true;
	} catch {
		return false;
	}
}

/** The embedding model a run was created with. */
export async function loadEmbeddingModel(engine: EngineId, runId: string): Promise<string> {
	const view = await apiPost<{ embedding_model: string }>(
		engine,
		`runs/${encodeURIComponent(runId)}/embeddings/query`,
		{ version: 1, run_id: runId }
	);
	return view.embedding_model;
}

export function searchMemories(
	engine: EngineId,
	runId: string,
	agentId: string,
	tick: number,
	ticksPerDay: number,
	query: string
): Promise<RetrieveResponse> {
	return apiPost<RetrieveResponse>(engine, `runs/${encodeURIComponent(runId)}/memories/retrieve`, {
		version: 1,
		run_id: runId,
		agent_id: agentId,
		tick,
		ticks_per_day: ticksPerDay,
		query,
		top_k: MAX_RANKED
	});
}
