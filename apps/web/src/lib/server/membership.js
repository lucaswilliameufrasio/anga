import fs from 'node:fs';

const AGENT_ID = /^[a-z0-9_-]{1,64}$/;
const RUN_ID = /^[A-Za-z0-9._~-]{1,128}$/;

/**
 * @typedef {{role: 'evaluator', agentId: null, runs: null} | {role: 'participant', agentId: string, runs: string[]}} Membership
 */

/**
 * Resolve an OIDC subject to a role and run membership from the configured JSON
 * file. Participants must name their bound resident and the run IDs they may
 * access; evaluators have access to every run. The file is read on every call
 * so revocations and run grants apply immediately, including on WS reconnect.
 *
 * @param {string | undefined} file
 * @param {string} sub
 * @returns {Membership | null}
 */
export function resolveMembership(file, sub) {
	if (!file) return null;
	/** @type {Record<string, unknown>} */
	let parsed;
	try {
		const raw = /** @type {unknown} */ (JSON.parse(fs.readFileSync(file, 'utf8')));
		if (typeof raw !== 'object' || raw === null) return null;
		parsed = /** @type {Record<string, unknown>} */ (raw);
	} catch {
		return null;
	}
	if (typeof parsed !== 'object' || parsed === null) return null;
	const members = /** @type {{members?: unknown}} */ (parsed).members;
	if (typeof members !== 'object' || members === null) return null;
	const entry = /** @type {Record<string, unknown>} */ (members)[sub];
	return normalizeMemberEntry(entry);
}

const SUB_ID = /^[A-Za-z0-9._~-]{1,128}$/;

/**
 * @param {unknown} sub
 * @returns {sub is string}
 */
export function isValidSub(sub) {
	return typeof sub === 'string' && SUB_ID.test(sub);
}

/**
 * Normalize one membership entry from a file, database row or admin request.
 * Participants require a bound resident and an explicit run allow-list.
 *
 * @param {unknown} entry
 * @returns {Membership | null}
 */
export function normalizeMemberEntry(entry) {
	if (typeof entry !== 'object' || entry === null || Array.isArray(entry)) return null;
	const record = /** @type {Record<string, unknown>} */ (entry);
	if (record.role === 'evaluator') {
		return { role: 'evaluator', agentId: null, runs: null };
	}
	if (record.role !== 'participant') return null;
	if (typeof record.agentId !== 'string' || !AGENT_ID.test(record.agentId)) return null;
	if (!Array.isArray(record.runs)) return null;
	const runs = /** @type {string[]} */ ([]);
	for (const runId of /** @type {unknown[]} */ (record.runs)) {
		if (typeof runId !== 'string' || !RUN_ID.test(runId)) return null;
		runs.push(runId);
	}
	return { role: 'participant', agentId: record.agentId, runs: [...new Set(runs)] };
}

/**
 * @param {Membership} membership
 * @param {string} runId
 * @returns {boolean}
 */
export function canAccessRun(membership, runId) {
	if (membership.role === 'evaluator') return true;
	return membership.runs.includes(runId);
}
