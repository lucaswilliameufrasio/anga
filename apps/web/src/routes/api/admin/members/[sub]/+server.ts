import type { RequestHandler } from './$types';
import { getAuthConfig } from '#lib/server/config.js';
import { isValidSub, normalizeMemberEntry } from '#lib/server/membership.js';
import { deleteMember, storeKind, upsertMember } from '#lib/server/membership-store.js';

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { 'content-type': 'application/json', 'cache-control': 'no-store' }
	});
}

type EvaluatorResult =
	| { ok: false; error: Response }
	| { ok: true; config: ReturnType<typeof getAuthConfig>; self: string | null };

function evaluator(event: Parameters<RequestHandler>[0]): EvaluatorResult {
	const config = getAuthConfig();
	if (!config.enabled) return { ok: false, error: json({ error: 'oidc_required' }, 409) };
	const auth = event.locals.auth;
	if (!auth || auth.mode !== 'oidc') {
		return { ok: false, error: json({ error: 'unauthenticated' }, 401) };
	}
	if (auth.role !== 'evaluator') return { ok: false, error: json({ error: 'forbidden' }, 403) };
	if (!auth.user?.mfa) return { ok: false, error: json({ error: 'mfa_required' }, 403) };
	if (!storeKind(config)) {
		return { ok: false, error: json({ error: 'membership_not_configured' }, 409) };
	}
	return { ok: true, config, self: auth.user?.sub ?? null };
}

export const PUT: RequestHandler = async (event) => {
	const context = evaluator(event);
	if (!context.ok) return context.error;
	const sub = event.params.sub;
	if (!isValidSub(sub)) return json({ error: 'invalid_sub' }, 422);
	const text = await event.request.text();
	if (text.length > 65536) return json({ error: 'payload_too_large' }, 413);
	let parsed: unknown;
	try {
		parsed = JSON.parse(text);
	} catch {
		return json({ error: 'invalid_json' }, 422);
	}
	if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
		return json({ error: 'invalid_member' }, 422);
	}
	const record = parsed as Record<string, unknown>;
	const allowed = new Set(['role', 'agentId', 'runs']);
	if (Object.keys(record).some((key) => !allowed.has(key))) {
		return json({ error: 'invalid_member' }, 422);
	}
	const normalized = normalizeMemberEntry(record);
	if (!normalized) return json({ error: 'invalid_member' }, 422);
	if (normalized.role === 'participant' && normalized.runs.length === 0) {
		return json({ error: 'invalid_member' }, 422);
	}
	if (sub === context.self && normalized.role !== 'evaluator') {
		return json({ error: 'cannot_demote_self' }, 409);
	}
	try {
		return json({ member: upsertMember(context.config, sub, normalized) });
	} catch {
		return json({ error: 'membership_store_error' }, 500);
	}
};

export const DELETE: RequestHandler = (event) => {
	const context = evaluator(event);
	if (!context.ok) return context.error;
	const sub = event.params.sub;
	if (!isValidSub(sub)) return json({ error: 'invalid_sub' }, 422);
	if (sub === context.self) return json({ error: 'cannot_delete_self' }, 409);
	try {
		if (!deleteMember(context.config, sub)) return json({ error: 'not_found' }, 404);
		return json({ deleted: true });
	} catch {
		return json({ error: 'membership_store_error' }, 500);
	}
};
