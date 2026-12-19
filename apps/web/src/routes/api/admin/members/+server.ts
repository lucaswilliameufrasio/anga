import type { RequestHandler } from './$types';
import { getAuthConfig } from '#lib/server/config.js';
import { listMembers, storeKind } from '#lib/server/membership-store.js';

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { 'content-type': 'application/json', 'cache-control': 'no-store' }
	});
}

export const GET: RequestHandler = (event) => {
	const config = getAuthConfig();
	if (!config.enabled) return json({ error: 'oidc_required' }, 409);
	const auth = event.locals.auth;
	if (!auth || auth.mode !== 'oidc') return json({ error: 'unauthenticated' }, 401);
	if (auth.role !== 'evaluator') return json({ error: 'forbidden' }, 403);
	if (!auth.user?.mfa) return json({ error: 'mfa_required' }, 403);
	const store = storeKind(config);
	if (!store) return json({ error: 'membership_not_configured' }, 409);
	try {
		return json({ store, self: auth.user?.sub ?? null, members: listMembers(config) });
	} catch {
		return json({ error: 'membership_store_error' }, 500);
	}
};
