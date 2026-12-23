import type { Handle } from '@sveltejs/kit/hooks';
import { getAuthConfig, AuthConfigError } from '#lib/server/config.js';
import { authenticate, isAllowedOrigin, isLoopbackHost } from '#lib/server/auth.js';
import type { AuthConfig } from '#lib/server/config.js';
import type { AuthContext } from '#lib/server/types.js';
import { resolveMembershipFromConfig } from '#lib/server/membership-store.js';
import { refreshTokenSet, verifyIdToken } from '#lib/server/oidc';
import { refreshTokenSetOnce } from '#lib/server/refresh.js';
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

const UNSAFE_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

function jsonError(status: number, error: string): Response {
	return new Response(JSON.stringify({ error }), {
		status,
		headers: { 'content-type': 'application/json', 'cache-control': 'no-store' }
	});
}

function isPublicAsset(pathname: string): boolean {
	if (pathname.startsWith('/_app/')) return true;
	if (
		pathname.startsWith('/fonts/') ||
		pathname.startsWith('/avatars/') ||
		pathname.startsWith('/scenes/')
	) {
		return true;
	}
	return pathname === '/favicon.svg' || pathname === '/robots.txt' || pathname === '/favicon.ico';
}

function isAuthPath(pathname: string): boolean {
	return pathname === '/auth' || pathname.startsWith('/auth/');
}

function redirect(status: number, location: string): Response {
	return new Response(null, {
		status,
		headers: { location, 'cache-control': 'no-store' }
	});
}

function withCookies(response: Response, cookies: string[]): Response {
	if (cookies.length === 0) return response;
	const headers = new Headers(response.headers);
	for (const cookie of cookies) headers.append('set-cookie', cookie);
	return new Response(response.body, {
		status: response.status,
		statusText: response.statusText,
		headers
	});
}

function participantRedirect(pathname: string, context: AuthContext): Response | null {
	if (context.role !== 'participant') return null;
	if (pathname === '/lab' || pathname.startsWith('/lab/')) {
		return redirect(303, '/?auth_denied=lab');
	}
	if (pathname === '/admin' || pathname.startsWith('/admin/')) {
		return redirect(303, '/?auth_denied=admin');
	}
	return null;
}

interface RefreshOutcome {
	context: AuthContext | null;
	reason: 'failed' | 'not_member' | null;
	cookies: string[];
}

async function refreshSession(
	event: Parameters<Handle>[0]['event'],
	config: AuthConfig
): Promise<RefreshOutcome> {
	const cookies = parseCookies(event.request.headers.get('cookie'));
	const refresh = decryptRefreshToken(cookies[REFRESH_COOKIE], config.sessionSecret);
	if (!refresh) return { context: null, reason: null, cookies: [] };
	const secure = config.redirectUri.startsWith('https://');
	const clear = [
		clearCookie(SESSION_COOKIE, '/', secure),
		clearCookie(REFRESH_COOKIE, '/', secure)
	];
	try {
		const tokens = await refreshTokenSetOnce(config, refresh.token, refreshTokenSet);
		const identity = await verifyIdToken(tokens.idToken, config, null);
		if (identity.sub !== refresh.sub) {
			return { context: null, reason: 'failed', cookies: clear };
		}
		const membership = resolveMembershipFromConfig(config, identity.sub);
		if (!membership) return { context: null, reason: 'not_member', cookies: clear };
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
		const nextRefresh = encryptRefreshToken(
			{
				token: tokens.refreshToken ?? refresh.token,
				sub: identity.sub,
				exp: now + REFRESH_TTL_SECONDS
			},
			config.sessionSecret
		);
		return {
			context: {
				mode: 'oidc',
				role: membership.role,
				agentId: membership.agentId,
				runs: membership.runs,
				user: {
					sub: identity.sub,
					email: identity.email,
					email_verified: identity.emailVerified,
					name: identity.name,
					mfa
				},
				membership
			},
			reason: null,
			cookies: [
				serializeCookie(SESSION_COOKIE, session, {
					path: '/',
					httpOnly: true,
					sameSite: 'Lax',
					secure,
					maxAge: SESSION_TTL_SECONDS
				}),
				serializeCookie(REFRESH_COOKIE, nextRefresh, {
					path: '/',
					httpOnly: true,
					sameSite: 'Lax',
					secure,
					maxAge: REFRESH_TTL_SECONDS
				})
			]
		};
	} catch (error) {
		console.warn(
			`OIDC session refresh failed: ${error instanceof Error ? error.message : String(error)}`
		);
		return { context: null, reason: 'failed', cookies: clear };
	}
}

/**
 * Server-mode authentication boundary. Local mode enforces loopback Host and
 * same-origin browser requests; OIDC mode requires a signed HttpOnly session
 * mapped to current run membership (renewing from the rotating refresh cookie
 * when the session expired), and keeps the participant out of Lab/admin.
 */
export const handle: Handle = async ({ event, resolve }) => {
	const pathname = event.url.pathname;
	const method = event.request.method.toUpperCase();
	const host = event.request.headers.get('host');

	let config: AuthConfig;
	try {
		config = getAuthConfig();
	} catch (error) {
		const message = error instanceof AuthConfigError ? error.message : 'invalid auth configuration';
		console.error(`auth configuration error: ${message}`);
		if (pathname.startsWith('/api/')) return jsonError(500, 'auth_misconfigured');
		return new Response('Authentication is not configured.', {
			status: 500,
			headers: { 'content-type': 'text/plain; charset=utf-8', 'cache-control': 'no-store' }
		});
	}

	if (UNSAFE_METHODS.has(method)) {
		const origin = event.request.headers.get('origin');
		if (!isAllowedOrigin(origin, host, config.origin || undefined)) {
			if (pathname.startsWith('/api/')) return jsonError(403, 'cross_origin');
			return new Response('Cross-origin request rejected.', {
				status: 403,
				headers: { 'content-type': 'text/plain; charset=utf-8' }
			});
		}
	}

	if (!config.enabled) {
		if (!isLoopbackHost(host)) {
			if (pathname.startsWith('/api/')) return jsonError(403, 'loopback_only');
			return new Response('Local mode only accepts loopback Host headers.', {
				status: 403,
				headers: { 'content-type': 'text/plain; charset=utf-8' }
			});
		}
		if (pathname === '/admin' || pathname.startsWith('/admin/')) {
			return redirect(303, '/');
		}
		const local = authenticate(null, config);
		if (local.ok) event.locals.auth = local.context;
		return resolve(event);
	}

	// Auth endpoints validate their own session/state; assets needed by the
	// signed-out/denied pages stay reachable without authentication.
	if (isAuthPath(pathname) || isPublicAsset(pathname)) {
		const result = authenticate(event.request.headers.get('cookie'), config);
		event.locals.auth = result.ok ? result.context : undefined;
		return resolve(event);
	}

	const result = authenticate(event.request.headers.get('cookie'), config);
	let setCookies: string[] = [];
	if (!result.ok && result.reason === 'unauthenticated') {
		const refreshed = await refreshSession(event, config);
		setCookies = refreshed.cookies;
		if (refreshed.context) {
			event.locals.auth = refreshed.context;
			const blocked = participantRedirect(pathname, refreshed.context);
			if (blocked) return withCookies(blocked, setCookies);
			return withCookies(await resolve(event), setCookies);
		}
		if (refreshed.reason === 'not_member') {
			if (pathname.startsWith('/api/')) {
				return withCookies(jsonError(403, 'not_member'), setCookies);
			}
			return withCookies(redirect(303, '/auth/denied?reason=not_member'), setCookies);
		}
	}
	if (!result.ok) {
		if (pathname.startsWith('/api/')) {
			const response = jsonError(result.reason === 'not_member' ? 403 : 401, result.reason);
			return withCookies(response, setCookies);
		}
		if (result.reason === 'not_member') {
			return withCookies(redirect(303, '/auth/denied?reason=not_member'), setCookies);
		}
		const returnTo = `${pathname}${event.url.search}`;
		return withCookies(
			redirect(303, `/auth/login?returnTo=${encodeURIComponent(returnTo)}`),
			setCookies
		);
	}
	event.locals.auth = result.context;

	const blocked = participantRedirect(pathname, result.context);
	if (blocked) return blocked;

	return resolve(event);
};
