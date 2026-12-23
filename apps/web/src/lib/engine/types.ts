import type { WorldSnapshot } from '#lib/world/model';

export type EngineId = 'python' | 'rust';
export type Branch = string;
export type Provenance = 'direct' | 'reported' | 'inferred';
export type BeliefValue = 'paid' | 'open' | 'overdue' | 'none';

export interface RunAgent {
	agent_id: string;
	balance: number;
	persona: string;
}

export interface RunIntervention {
	id: string;
	actor: string;
	origin: string;
	events: Array<Record<string, unknown>>;
	event?: Record<string, unknown>;
}

export interface RunView {
	version: number;
	run_id: string;
	scenario: string;
	branch: Branch;
	seed: number;
	ticks_per_day: number;
	last_tick: number;
	current_tick: number;
	completed: boolean;
	parent_run_id: string | null;
	fork_tick: number | null;
	intervention: RunIntervention | null;
	agents: RunAgent[];
	/** Present when the scenario declares subsystems (Phase 16). */
	disabled_subsystems?: string[];
	/** Present while at least one resident is inactive. */
	inactive_agents?: string[];
}

export interface AgentStatusRow {
	agent_id: string;
	active: boolean;
	since_tick: number;
}

export interface JobRow {
	job_id: string;
	employer_id: string;
	employee_id: string;
	wage: number;
	pay_every: number;
	started_tick: number;
	ended_tick: number | null;
	status: 'active' | 'ended';
}

export interface PropertyRow {
	property_id: string;
	title: string;
	owner_id: string;
	rent?: number;
	rent_every?: number;
	rent_started_tick?: number;
	tenant_id?: string | null;
}

export interface MarketRow {
	good_id: string;
	price: number;
}

export interface SlotRow {
	agent_id: string;
	controller: string;
	claimed_tick: number;
}

export interface MemoryRow {
	memory_id: string;
	agent_id: string;
	kind: string;
	text: string;
	source: string;
	importance: number;
	affect: number;
	created_tick: number;
	pinned: boolean;
	retired_tick: number | null;
	last_used_tick: number | null;
	embedding_model: string;
}

export interface BeliefRow {
	agent_id: string;
	subject_id: string;
	predicate: string;
	value: string;
	confidence: number;
	evidence_memory_id: string;
	valid_from_tick: number;
	valid_until_tick: number | null;
	settles_memory_id: string | null;
}

export interface RelationshipRow {
	agent_id: string;
	target_id: string;
	trust: number;
	affection: number;
	attraction: number;
	delta: number;
	affection_delta: number;
	attraction_delta: number;
	evidence_memory_id: string;
	valid_from_tick: number;
	valid_until_tick: number | null;
}

export interface SnapshotEvent {
	seq: number;
	kind: string;
	tick: number;
	event_id: string;
	payload: Record<string, unknown>;
}

export interface Snapshot {
	version: number;
	scenario: string;
	branch: Branch;
	seed: number;
	ticks_per_day: number;
	tick: number;
	agents: RunAgent[];
	perceptions?: Array<Record<string, unknown>>;
	memories: MemoryRow[];
	memory_evidence?: Array<Record<string, unknown>>;
	memory_unpins?: Array<Record<string, unknown>>;
	beliefs: BeliefRow[];
	relationships: RelationshipRow[];
	profiles?: Array<Record<string, unknown>>;
	emotions?: Array<Record<string, unknown>>;
	reflection_sources?: Array<Record<string, unknown>>;
	jobs?: JobRow[];
	properties?: PropertyRow[];
	market?: MarketRow[];
	slots?: SlotRow[];
	world?: WorldSnapshot;
	subsystems?: Record<string, Record<string, unknown>>;
	agent_status?: AgentStatusRow[];
	events: SnapshotEvent[];
	model_profiles: Array<{
		agent_id: string;
		provider: string;
		model: string;
		mode: string;
		cassette_id: string | null;
		updated_tick: number;
	}>;
}

export interface CheckpointResponse {
	version: number;
	run_id: string;
	tick: number;
	state_digest: string;
	snapshot: Snapshot;
}

export interface StreamPayload {
	[id: string]: unknown;
}

export interface StreamEntry {
	version: number;
	run_id: string;
	seq: number;
	tick: number;
	kind: string;
	payload: StreamPayload;
}

export interface StreamResponse {
	version: number;
	run_id: string;
	after_seq: number;
	next_seq: number;
	has_more: boolean;
	entries: StreamEntry[];
}

export interface StreamWireFrame {
	version: number;
	run_id: string;
	type: 'ready' | 'entries';
	after_seq: number;
	next_seq?: number;
	has_more?: boolean;
	entries?: StreamEntry[];
}
