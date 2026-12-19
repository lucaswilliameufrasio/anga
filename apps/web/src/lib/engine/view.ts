import type {
	BeliefRow,
	BeliefValue,
	MemoryRow,
	Provenance,
	RelationshipRow,
	Snapshot,
	SnapshotEvent
} from './types';
import { residentName as defaultResidentName } from '#lib/data/jandaia';

export interface BeliefView {
	value: BeliefValue;
	confidence: number | null;
	evidence: string | null;
	source: Provenance | null;
}

export interface RelationshipView {
	targetId: string;
	targetName: string;
	trust: number | null;
	affection: number | null;
	attraction: number | null;
}

export interface MemoryLine {
	id: string;
	provenance: Provenance;
}

export interface HeadlineDialogue {
	kind: 'dialogue';
	text: string;
	dialogueId: string;
	speakerId: string;
	toId: string;
	subjectId: string | null;
	isSpeaker: boolean;
	action: string;
	tokens: number;
}

export interface HeadlineMemory {
	kind: 'memory';
	memoryId: string;
	text: string;
	memoryKind: string;
	provenance: Provenance;
}

export interface HeadlineEmpty {
	kind: 'empty';
}

export type Headline = HeadlineDialogue | HeadlineMemory | HeadlineEmpty;

export interface ResidentView {
	residentId: string;
	tick: number;
	headline: Headline;
	belief: BeliefView;
	relationship: RelationshipView;
	memories: MemoryLine[];
}

export interface ViewOptions {
	nameFor?: (id: string) => string;
}

const NO_BELIEF: BeliefView = {
	value: 'none',
	confidence: null,
	evidence: null,
	source: null
};

function asString(value: unknown): string | null {
	return typeof value === 'string' && value.length > 0 ? value : null;
}

function asProvenance(value: unknown): Provenance {
	return value === 'reported' || value === 'inferred' ? value : 'direct';
}

function asBeliefValue(value: string): BeliefValue {
	if (value === 'paid' || value === 'open' || value === 'overdue') return value;
	return 'none';
}

function isActiveAt(
	row: { valid_from_tick: number; valid_until_tick: number | null },
	tick: number
): boolean {
	return (
		row.valid_from_tick <= tick && (row.valid_until_tick === null || row.valid_until_tick > tick)
	);
}

function activeMemories(snapshot: Snapshot, residentId: string): MemoryRow[] {
	return snapshot.memories.filter(
		(memory) =>
			memory.agent_id === residentId &&
			memory.created_tick <= snapshot.tick &&
			(memory.retired_tick === null || memory.retired_tick > snapshot.tick)
	);
}

function activeBelief(snapshot: Snapshot, residentId: string): BeliefRow | null {
	const rows = snapshot.beliefs.filter(
		(belief) =>
			belief.agent_id === residentId &&
			belief.predicate === 'loan_status' &&
			isActiveAt(belief, snapshot.tick)
	);
	return rows.sort((a, b) => b.valid_from_tick - a.valid_from_tick)[0] ?? null;
}

function activeRelationship(snapshot: Snapshot, residentId: string): RelationshipRow | null {
	const rows = snapshot.relationships.filter(
		(row) => row.agent_id === residentId && isActiveAt(row, snapshot.tick)
	);
	return rows.sort((a, b) => b.valid_from_tick - a.valid_from_tick)[0] ?? null;
}

function dialogueTokens(payload: Record<string, unknown>): number {
	const usage = payload.usage;
	if (typeof usage !== 'object' || usage === null) return 0;
	const record = usage as Record<string, unknown>;
	const input = typeof record.input_tokens === 'number' ? record.input_tokens : 0;
	const output = typeof record.output_tokens === 'number' ? record.output_tokens : 0;
	return input + output;
}

function latestDialogue(
	snapshot: Snapshot,
	residentId: string
): { event: SnapshotEvent; payload: Record<string, unknown> } | null {
	const candidates = snapshot.events.filter((event) => {
		if (event.kind !== 'dialogue' && event.payload.kind !== 'dialogue') return false;
		if (event.tick > snapshot.tick) return false;
		return event.payload.speaker === residentId || event.payload.to === residentId;
	});
	const event = candidates.sort((a, b) => b.seq - a.seq)[0];
	return event ? { event, payload: event.payload } : null;
}

export function buildResidentView(
	residentId: string,
	snapshot: Snapshot,
	options: ViewOptions = {}
): ResidentView {
	const nameFor = options.nameFor ?? defaultResidentName;
	const tick = snapshot.tick;
	const memories = activeMemories(snapshot, residentId);
	const beliefRow = activeBelief(snapshot, residentId);
	const beliefMemory = beliefRow
		? (snapshot.memories.find(
				(memory) =>
					memory.agent_id === residentId && memory.memory_id === beliefRow.evidence_memory_id
			) ?? null)
		: null;

	const belief: BeliefView = beliefRow
		? {
				value: asBeliefValue(beliefRow.value),
				confidence: beliefRow.confidence,
				evidence: beliefRow.evidence_memory_id,
				source: beliefMemory ? asProvenance(beliefMemory.source) : 'direct'
			}
		: NO_BELIEF;

	const relationshipRow = activeRelationship(snapshot, residentId);
	const fallbackTarget =
		snapshot.agents.find((agent) => agent.agent_id !== residentId)?.agent_id ?? residentId;
	const relationship: RelationshipView = relationshipRow
		? {
				targetId: relationshipRow.target_id,
				targetName: nameFor(relationshipRow.target_id),
				trust: relationshipRow.trust,
				affection: relationshipRow.affection,
				attraction: relationshipRow.attraction
			}
		: {
				targetId: fallbackTarget,
				targetName: nameFor(fallbackTarget),
				trust: null,
				affection: null,
				attraction: null
			};

	const dialogue = latestDialogue(snapshot, residentId);
	let headline: Headline = { kind: 'empty' };
	if (dialogue) {
		const payload = dialogue.payload;
		const speakerId = asString(payload.speaker) ?? '';
		const toId = asString(payload.to) ?? '';
		headline = {
			kind: 'dialogue',
			text: asString(payload.text) ?? '',
			dialogueId: asString(payload.id) ?? dialogue.event.event_id,
			speakerId,
			toId,
			subjectId: asString(payload.subject_id),
			isSpeaker: speakerId === residentId,
			action: asString(payload.action) ?? 'say',
			tokens: dialogueTokens(payload)
		};
	} else if (
		beliefMemory &&
		memories.some((memory) => memory.memory_id === beliefMemory.memory_id)
	) {
		headline = {
			kind: 'memory',
			memoryId: beliefMemory.memory_id,
			text: beliefMemory.text,
			memoryKind: beliefMemory.kind,
			provenance: asProvenance(beliefMemory.source)
		};
	} else if (memories.length > 0) {
		const latest = [...memories].sort(
			(a, b) =>
				b.created_tick - a.created_tick ||
				b.importance - a.importance ||
				a.memory_id.localeCompare(b.memory_id)
		)[0];
		headline = {
			kind: 'memory',
			memoryId: latest.memory_id,
			text: latest.text,
			memoryKind: latest.kind,
			provenance: asProvenance(latest.source)
		};
	}

	const recent = [...memories]
		.sort(
			(a, b) =>
				b.created_tick - a.created_tick ||
				b.importance - a.importance ||
				a.memory_id.localeCompare(b.memory_id)
		)
		.slice(0, 3)
		.map((memory) => ({
			id: memory.memory_id,
			provenance: asProvenance(memory.source)
		}));

	return {
		residentId,
		tick,
		headline,
		belief,
		relationship,
		memories: recent
	};
}
