import type { RequestHandler } from './$types';
import { ANGA_PYTHON_URL, ANGA_RUST_URL } from '$app/env/private';
import { getAuthConfig } from '#lib/server/config.js';
import { canAccessRun } from '#lib/server/membership.js';
import { storeKind, upsertMember } from '#lib/server/membership-store.js';

const BASES: Record<string, string> = {
	python: ANGA_PYTHON_URL,
	rust: ANGA_RUST_URL
};
const RUN_ID = /^[A-Za-z0-9._~-]{1,128}$/;

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { 'content-type': 'application/json', 'cache-control': 'no-store' }
	});
}

/**
 * Explicit hand-back of a participant's bound resident. Releases the engine
 * slot best-effort (recording the slot_release event when one exists), then
 * removes the run from the member's allow-list so further proxy requests and
 * WebSocket upgrades are denied immediately.
 */
export const POST: RequestHandler = async (event) => {
	const config = getAuthConfig();
	if (!config.enabled) return json({ error: 'oidc_required' }, 409);
	const auth = event.locals.auth;
	if (!auth || auth.mode !== 'oidc') return json({ error: 'unauthenticated' }, 401);
	if (auth.role !== 'participant' || !auth.agentId || !auth.user?.sub || !auth.membership) {
		return json({ error: 'forbidden' }, 403);
	}
	if (!storeKind(config)) return json({ error: 'membership_not_configured' }, 409);
	const text = await event.request.text();
	if (text.length > 65536) return json({ error: 'payload_too_large' }, 413);
	let parsed: unknown;
	try {
		parsed = JSON.parse(text);
	} catch {
		return json({ error: 'invalid_json' }, 422);
	}
	if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
		return json({ error: 'invalid_request' }, 422);
	}
	const record = parsed as { engine?: unknown; run_id?: unknown };
	if (typeof record.engine !== 'string' || !(record.engine in BASES)) {
		return json({ error: 'unknown_engine' }, 422);
	}
	if (typeof record.run_id !== 'string' || !RUN_ID.test(record.run_id)) {
		return json({ error: 'invalid_run_id' }, 422);
	}
	const runId = record.run_id;
	if (!canAccessRun(auth.membership, runId)) return json({ error: 'run_forbidden' }, 403);

	let slotReleased = false;
	try {
		const upstream = await fetch(
			`${BASES[record.engine].replace(/\/+$/, '')}/runs/${encodeURIComponent(runId)}/slots/release`,
			{
				method: 'POST',
				headers: { 'content-type': 'application/json' },
				body: JSON.stringify({
					version: 1,
					run_id: runId,
					agent_id: auth.agentId,
					controller: auth.user.sub
				}),
				signal: AbortSignal.timeout(15000)
			}
		);
		if (upstream.ok) {
			slotReleased = true;
		} else if (upstream.status !== 409) {
			return json({ error: 'slot_release_failed' }, 502);
		}
	} catch {
		return json({ error: 'engine_unavailable' }, 503);
	}

	const remaining = (auth.membership.runs ?? []).filter((id) => id !== runId);
	try {
		upsertMember(config, auth.user.sub, {
			role: 'participant',
			agentId: auth.agentId,
			runs: remaining
		});
	} catch {
		return json({ error: 'membership_store_error' }, 500);
	}
	return json({
		released: true,
		engine: record.engine,
		run_id: runId,
		agent_id: auth.agentId,
		slot_released: slotReleased,
		runs: remaining
	});
};
