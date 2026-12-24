import type { RequestHandler } from './$types';
import { getAuthConfig, revokeRefreshToken } from '#lib/server/oidc';
import { isAllowedOrigin } from '#lib/server/auth.js';
import { forgetRefresh } from '#lib/server/refresh.js';
import {
	AUTH_TX_COOKIE,
	REFRESH_COOKIE,
	SESSION_COOKIE,
	clearCookie,
	decryptRefreshToken,
	parseCookies
} from '#lib/server/session.js';

export const POST: RequestHandler = async ({ request }) => {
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
	const cookies = parseCookies(request.headers.get('cookie'));
	const refresh = decryptRefreshToken(cookies[REFRESH_COOKIE], config.sessionSecret);
	if (refresh) {
		forgetRefresh(config, refresh.token);
		try {
			await revokeRefreshToken(config, refresh.token);
		} catch (error) {
			console.warn(
				`OIDC refresh revocation failed: ${error instanceof Error ? error.message : String(error)}`
			);
		}
	}
	const secure = config.redirectUri.startsWith('https://');
	const headers = new Headers({
		location: '/auth/signed-out',
		'cache-control': 'no-store'
	});
	headers.append('set-cookie', clearCookie(SESSION_COOKIE, '/', secure));
	headers.append('set-cookie', clearCookie(REFRESH_COOKIE, '/', secure));
	headers.append('set-cookie', clearCookie(AUTH_TX_COOKIE, '/auth', secure));
	return new Response(null, { status: 303, headers });
};
