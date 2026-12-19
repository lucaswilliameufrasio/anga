import type { RequestHandler } from './$types';
import { getAuthConfig, refreshTokenSet, verifyIdToken } from '#lib/server/oidc';
import { refreshTokenSetOnce } from '#lib/server/refresh.js';
import { isAllowedOrigin } from '#lib/server/auth.js';
import { resolveMembershipFromConfig } from '#lib/server/membership-store.js';
import {
	REFRESH_COOKIE,
	REFRESH_TTL_SECONDS,
	SESSION_COOKIE,
	SESSION_TTL_SECONDS,
	clearCookie,
	decryptRefreshToken,
	encryptRefreshToken,
	parseCookies,
	serializeCookie,
	signToken
} from '#lib/server/session.js';

function json(body: unknown, status = 200, headers?: Headers): Response {
	const merged = new Headers(headers ?? {});
	merged.set('content-type', 'application/json');
	merged.set('cache-control', 'no-store');
	return new Response(JSON.stringify(body), { status, headers: merged });
}

export const POST: RequestHandler = async ({ request }) => {
	const config = getAuthConfig();
	if (!config.enabled) return json({ error: 'oidc_required' }, 409);
	const host = request.headers.get('host');
	if (!isAllowedOrigin(request.headers.get('origin'), host, config.origin || undefined)) {
		return json({ error: 'cross_origin' }, 403);
	}
	const secure = config.redirectUri.startsWith('https://');
	const cookies = parseCookies(request.headers.get('cookie'));
	const refresh = decryptRefreshToken(cookies[REFRESH_COOKIE], config.sessionSecret);
	const clearHeaders = new Headers();
	clearHeaders.append('set-cookie', clearCookie(SESSION_COOKIE, '/', secure));
	clearHeaders.append('set-cookie', clearCookie(REFRESH_COOKIE, '/', secure));
	if (!refresh) return json({ error: 'invalid_refresh' }, 401, clearHeaders);

	try {
		const tokens = await refreshTokenSetOnce(config, refresh.token, refreshTokenSet);
		const identity = await verifyIdToken(tokens.idToken, config, null);
		if (identity.sub !== refresh.sub) throw new Error('refresh subject mismatch');
		const membership = resolveMembershipFromConfig(config, identity.sub);
		if (!membership) return json({ error: 'not_member' }, 403, clearHeaders);
		const now = Math.floor(Date.now() / 1000);
		const mfa = identity.amr.includes('mfa');
		const session = signToken(
			{
				sub: identity.sub,
				email: identity.email,
				email_verified: identity.emailVerified,
				name: identity.name,
				mfa,
				iat: now,
				exp: now + SESSION_TTL_SECONDS
			},
			config.sessionSecret
		);
		const encrypted = encryptRefreshToken(
			{
				token: tokens.refreshToken ?? refresh.token,
				sub: identity.sub,
				exp: now + REFRESH_TTL_SECONDS
			},
			config.sessionSecret
		);
		const headers = new Headers();
		headers.append(
			'set-cookie',
			serializeCookie(SESSION_COOKIE, session, {
				path: '/',
				httpOnly: true,
				sameSite: 'Lax',
				secure,
				maxAge: SESSION_TTL_SECONDS
			})
		);
		headers.append(
			'set-cookie',
			serializeCookie(REFRESH_COOKIE, encrypted, {
				path: '/',
				httpOnly: true,
				sameSite: 'Lax',
				secure,
				maxAge: REFRESH_TTL_SECONDS
			})
		);
		return json(
			{
				mode: 'oidc',
				authenticated: true,
				user: {
					sub: identity.sub,
					email: identity.email,
					email_verified: identity.emailVerified,
					name: identity.name,
					mfa
				},
				membership: {
					role: membership.role,
					agentId: membership.agentId,
					runs: membership.runs
				}
			},
			200,
			headers
		);
	} catch (error) {
		console.warn(`OIDC refresh failed: ${error instanceof Error ? error.message : String(error)}`);
		return json({ error: 'refresh_failed' }, 401, clearHeaders);
	}
};
