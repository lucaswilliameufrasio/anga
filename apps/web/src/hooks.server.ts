import type { Handle } from '@sveltejs/kit/hooks';
import { getAuthConfig, AuthConfigError } from '#lib/server/config.js';
import { authenticate, isAllowedOrigin, isLoopbackHost } from '#lib/server/auth.js';
import type { AuthConfig } from '#lib/server/config.js';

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

/**
 * Server-mode authentication boundary. Local mode enforces loopback Host and
 * same-origin browser requests; OIDC mode requires a signed HttpOnly session
 * mapped to current run membership, and keeps the participant out of the Lab.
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
	if (!result.ok) {
		if (pathname.startsWith('/api/')) {
			return jsonError(result.reason === 'not_member' ? 403 : 401, result.reason);
		}
		if (result.reason === 'not_member') {
			return redirect(303, '/auth/denied?reason=not_member');
		}
		const returnTo = `${pathname}${event.url.search}`;
		return redirect(303, `/auth/login?returnTo=${encodeURIComponent(returnTo)}`);
	}
	event.locals.auth = result.context;

	if (result.context.role === 'participant' && pathname === '/lab') {
		return redirect(303, '/?auth_denied=lab');
	}

	return resolve(event);
};
