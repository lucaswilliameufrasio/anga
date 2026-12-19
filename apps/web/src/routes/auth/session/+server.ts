import type { RequestHandler } from './$types';
import { getAuthConfig } from '#lib/server/oidc';
import { authenticate } from '#lib/server/auth.js';

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { 'content-type': 'application/json', 'cache-control': 'no-store' }
	});
}

export const GET: RequestHandler = ({ request }) => {
	const config = getAuthConfig();
	if (!config.enabled) {
		return json({ mode: 'local', authenticated: false, user: null, membership: null });
	}
	const result = authenticate(request.headers.get('cookie'), config);
	if (!result.ok) {
		return json({ error: result.reason }, result.reason === 'not_member' ? 403 : 401);
	}
	return json({
		mode: 'oidc',
		authenticated: true,
		user: result.context.user,
		membership: {
			role: result.context.role,
			agentId: result.context.agentId,
			runs: result.context.runs
		}
	});
};
