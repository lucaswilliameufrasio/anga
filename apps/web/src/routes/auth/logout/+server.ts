import type { RequestHandler } from './$types';
import { getAuthConfig } from '#lib/server/oidc';
import { isAllowedOrigin } from '#lib/server/auth.js';
import { AUTH_TX_COOKIE, SESSION_COOKIE, clearCookie } from '#lib/server/session.js';

export const POST: RequestHandler = ({ request }) => {
	const config = getAuthConfig();
	const host = request.headers.get('host');
	if (!isAllowedOrigin(request.headers.get('origin'), host, config.origin || undefined)) {
		return new Response(JSON.stringify({ error: 'cross_origin' }), {
			status: 403,
			headers: { 'content-type': 'application/json', 'cache-control': 'no-store' }
		});
	}
	if (!config.enabled) {
		return new Response(null, {
			status: 303,
			headers: { location: '/', 'cache-control': 'no-store' }
		});
	}
	const secure = config.redirectUri.startsWith('https://');
	const headers = new Headers({
		location: '/auth/signed-out',
		'cache-control': 'no-store'
	});
	headers.append('set-cookie', clearCookie(SESSION_COOKIE, '/', secure));
	headers.append('set-cookie', clearCookie(AUTH_TX_COOKIE, '/auth', secure));
	return new Response(null, { status: 303, headers });
};
