import { apiPost } from './client';
import type { EngineId } from './types';

/** Largest limit both engines accept (JSON-safe integer). */
export const MAX_MODEL_LIMIT = Number.MAX_SAFE_INTEGER;

export interface ModelBudget {
	call_limit: number | null;
	token_limit: number | null;
	calls_used: number;
	tokens_used: number;
	calls_remaining: number | null;
	tokens_remaining: number | null;
	exhausted: boolean;
}

export interface ModelPolicy {
	provider: string;
	model: string;
	mode: string;
	cassette_id: string | null;
	updated_tick: number;
}

export interface ModelUsageTotals {
	calls: number;
	input_tokens: number;
	output_tokens: number;
	cost_micros: number | null;
}

export interface ModelAgentAccounting extends ModelUsageTotals {
	agent_id: string;
	profile: ModelPolicy | null;
	budget: ModelBudget;
}

export interface ModelAccounting {
	version: number;
	run_id: string;
	tick: number;
	revision: string;
	budget: ModelBudget;
	agents: ModelAgentAccounting[];
	usage: Array<ModelUsageTotals & { agent_id: string; provider: string; model: string }>;
	models: Array<ModelUsageTotals & { provider: string; model: string }>;
	total: ModelUsageTotals;
	/** Largest estimated size of a reply's context; null sends every memory. */
	context_token_limit: number | null;
}

export interface ModelBudgetResponse {
	version: number;
	run_id: string;
	agent_id: string | null;
	call_limit: number | null;
	token_limit: number | null;
}

export function loadModelAccounting(engine: EngineId, runId: string): Promise<ModelAccounting> {
	return apiPost<ModelAccounting>(engine, `runs/${encodeURIComponent(runId)}/models/accounting`, {
		version: 1,
		run_id: runId
	});
}

export function setModelBudget(
	engine: EngineId,
	runId: string,
	agentId: string | null,
	callLimit: number | null,
	tokenLimit: number | null
): Promise<ModelBudgetResponse> {
	return apiPost<ModelBudgetResponse>(engine, `runs/${encodeURIComponent(runId)}/models/budget`, {
		version: 1,
		run_id: runId,
		agent_id: agentId,
		call_limit: callLimit,
		token_limit: tokenLimit
	});
}

export const MIN_CONTEXT_LIMIT = 1000;
export const MAX_CONTEXT_LIMIT = 1_000_000;

export function setModelContext(
	engine: EngineId,
	runId: string,
	tokenLimit: number | null
): Promise<{ version: number; run_id: string; token_limit: number | null }> {
	return apiPost(engine, `runs/${encodeURIComponent(runId)}/models/context`, {
		version: 1,
		run_id: runId,
		token_limit: tokenLimit
	});
}

/** Same rules as `parseLimit`, within the range a context limit accepts. */
export function parseContextLimit(raw: string): number | null | undefined {
	const value = parseLimit(raw);
	if (value === null || value === undefined) return value;
	return value >= MIN_CONTEXT_LIMIT && value <= MAX_CONTEXT_LIMIT ? value : undefined;
}

/**
 * Parse one limit field: blank means "no limit" (null); anything that is not a
 * non-negative integer within the engine range is rejected (undefined).
 */
export function parseLimit(raw: string): number | null | undefined {
	const text = raw.trim();
	if (text === '') return null;
	if (!/^\d{1,16}$/.test(text)) return undefined;
	const value = Number(text);
	return value <= MAX_MODEL_LIMIT ? value : undefined;
}
