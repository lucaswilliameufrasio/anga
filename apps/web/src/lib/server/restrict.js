/**
 * Participant-safe projections. These functions remove other residents' private
 * rows and evaluator metadata from engine responses before they cross the
 * server-mode boundary. Local mode and evaluator sessions never call them.
 */

/**
 * @param {unknown} payload
 * @returns {payload is Record<string, unknown>}
 */
function isRecord(payload) {
	return typeof payload === 'object' && payload !== null && !Array.isArray(payload);
}

/**
 * @param {Record<string, unknown>} payload
 * @returns {boolean}
 */
function isDialogue(payload) {
	return payload.kind === 'dialogue';
}

/**
 * A dialogue is visible only to its speaker and recipient.
 *
 * @param {Record<string, unknown>} payload
 * @param {string} agentId
 * @returns {boolean}
 */
function dialogueVisibleTo(payload, agentId) {
	return payload.speaker === agentId || payload.to === agentId;
}

/**
 * Scenario events without visible_to are public to every resident, matching the
 * engine runtime default.
 *
 * @param {Record<string, unknown>} payload
 * @param {string} agentId
 * @returns {boolean}
 */
function worldEventVisibleTo(payload, agentId) {
	if (!Array.isArray(payload.visible_to)) return true;
	return payload.visible_to.includes(agentId);
}

/**
 * Keep only the fields a participant needs to read a dialogue involving them;
 * drop model provider, request digest, usage and foreign evidence metadata.
 *
 * @param {Record<string, unknown>} payload
 * @returns {Record<string, unknown>}
 */
function sanitizeDialogue(payload) {
	/** @type {Record<string, unknown>} */
	const clean = {};
	for (const key of ['id', 'kind', 'tick', 'speaker', 'to', 'subject_id', 'text', 'action']) {
		if (key in payload) clean[key] = payload[key];
	}
	return clean;
}

/**
 * @param {unknown} payload
 * @param {string} agentId
 * @returns {Record<string, unknown> | null}
 */
function filterPayload(payload, agentId) {
	if (!isRecord(payload)) return null;
	if (isDialogue(payload)) {
		return dialogueVisibleTo(payload, agentId) ? sanitizeDialogue(payload) : null;
	}
	if (payload.kind === 'slot_claim' || payload.kind === 'slot_release') {
		return payload.agent_id === agentId ? payload : null;
	}
	return worldEventVisibleTo(payload, agentId) ? payload : null;
}

/**
 * @param {unknown} rows
 * @param {string} agentId
 * @returns {unknown[]}
 */
function ownRows(rows, agentId) {
	if (!Array.isArray(rows)) return [];
	return rows.filter((row) => isRecord(row) && row.agent_id === agentId);
}

/**
 * @param {unknown} runView
 * @param {string} agentId
 * @returns {unknown}
 */
export function filterRunView(runView, agentId) {
	if (!isRecord(runView)) return runView;
	const agents = Array.isArray(runView.agents)
		? runView.agents.filter((agent) => isRecord(agent) && agent.agent_id === agentId)
		: [];
	const slots = Array.isArray(runView.slots) ? ownRows(runView.slots, agentId) : [];
	return { ...runView, agents, slots, intervention: null };
}

/**
 * @param {unknown} snapshot
 * @param {string} agentId
 * @returns {Record<string, unknown>}
 */
export function filterSnapshot(snapshot, agentId) {
	const source = isRecord(snapshot) ? snapshot : {};
	const events = Array.isArray(source.events)
		? source.events.flatMap((event) => {
				if (!isRecord(event)) return [];
				const payload = filterPayload(event.payload, agentId);
				if (!payload) return [];
				return [{ ...event, payload }];
			})
		: [];
	// Subsystem states describe every resident (skills, health, votes...), so
	// participants never receive them.
	// The active model policy (provider, cassette, limits) is evaluator metadata,
	// like model_profiles below.
	const visible = { ...source };
	delete visible.subsystems;
	delete visible.model_policy;
	delete visible.model_context;
	return {
		...visible,
		agents: ownRows(source.agents, agentId),
		perceptions: ownRows(source.perceptions, agentId),
		memories: ownRows(source.memories, agentId),
		memory_evidence: ownRows(source.memory_evidence, agentId),
		memory_unpins: ownRows(source.memory_unpins, agentId),
		beliefs: ownRows(source.beliefs, agentId),
		relationships: ownRows(source.relationships, agentId),
		profiles: ownRows(source.profiles, agentId),
		emotions: ownRows(source.emotions, agentId),
		reflection_sources: ownRows(source.reflection_sources, agentId),
		model_profiles: [],
		slots: ownRows(source.slots, agentId),
		intervention: null,
		events
	};
}

/**
 * @param {unknown} response
 * @param {string} agentId
 * @returns {unknown}
 */
export function filterCheckpointResponse(response, agentId) {
	if (!isRecord(response)) return response;
	return {
		...response,
		// Full-state digests let observers compare hidden state and are evaluator data.
		state_digest: null,
		snapshot: filterSnapshot(response.snapshot, agentId)
	};
}

/**
 * Filter one committed stream entry. Checkpoints (full-state digests) and
 * maintenance rows (retired IDs for every agent) are dropped; visible events
 * and own dialogues are sanitized.
 *
 * @param {unknown} entry
 * @param {string} agentId
 * @returns {Record<string, unknown> | null}
 */
export function filterStreamEntry(entry, agentId) {
	if (!isRecord(entry)) return null;
	if (entry.kind === 'event') {
		const payload = filterPayload(entry.payload, agentId);
		return payload ? { ...entry, payload } : null;
	}
	if (entry.kind === 'dialogue') {
		if (!isRecord(entry.payload) || !dialogueVisibleTo(entry.payload, agentId)) return null;
		return { ...entry, payload: sanitizeDialogue(entry.payload) };
	}
	if (entry.kind === 'maintenance' || entry.kind === 'checkpoint') return null;
	return null;
}

/**
 * Keep original cursor fields (after_seq/next_seq/has_more) so filtered batches
 * still advance the client cursor past dropped entries.
 *
 * @param {unknown} response
 * @param {string} agentId
 * @returns {unknown}
 */
export function filterStreamResponse(response, agentId) {
	if (!isRecord(response)) return response;
	const entries = Array.isArray(response.entries)
		? response.entries.flatMap((entry) => {
				const filtered = filterStreamEntry(entry, agentId);
				return filtered ? [filtered] : [];
			})
		: [];
	return { ...response, entries };
}

/**
 * @param {unknown} frame
 * @param {string} agentId
 * @returns {unknown}
 */
export function filterStreamFrame(frame, agentId) {
	if (!isRecord(frame)) return frame;
	if (frame.type !== 'entries' || !Array.isArray(frame.entries)) return frame;
	const entries = frame.entries.flatMap((entry) => {
		const filtered = filterStreamEntry(entry, agentId);
		return filtered ? [filtered] : [];
	});
	return { ...frame, entries };
}
