import type { RequestHandler } from './$types';
import { getAuthConfig, exchangeCodeForIdToken, verifyIdToken } from '#lib/server/oidc';
import { resolveMembership } from '#lib/server/membership.js';
import {
	AUTH_TX_COOKIE,
	SESSION_COOKIE,
	SESSION_TTL_SECONDS,
	clearCookie,
	parseCookies,
	safeEqual,
	sanitizeReturnTo,
	serializeCookie,
	signToken,
	verifyToken
} from '#lib/server/session.js';
import type { StatePayload } from '#lib/server/types.js';

const DENIED = '/auth/denied?reason=';

export const GET: RequestHandler = async ({ request, url }) => {
	const config = getAuthConfig();
	if (!config.enabled) return new Response(null, { status: 303, headers: { location: '/' } });

	const secure = config.redirectUri.startsWith('https://');
	const deny = (reason: string, clearTx: boolean) => {
		const headers = new Headers({ location: `${DENIED}${reason}`, 'cache-control': 'no-store' });
		if (clearTx) headers.append('set-cookie', clearCookie(AUTH_TX_COOKIE, '/auth', secure));
		return new Response(null, { status: 303, headers });
	};

	const cookies = parseCookies(request.headers.get('cookie'));
	const tx = verifyToken(cookies[AUTH_TX_COOKIE], config.sessionSecret) as StatePayload | null;
	if (!tx || typeof tx.state !== 'string' || typeof tx.nonce !== 'string') {
		return deny('login_expired', Boolean(cookies[AUTH_TX_COOKIE]));
	}

	const error = url.searchParams.get('error');
	if (error) {
		if (error === 'access_denied') return deny('access_denied', true);
		return deny('idp_error', true);
	}
	const state = url.searchParams.get('state') ?? '';
	const code = url.searchParams.get('code') ?? '';
	if (!state || !safeEqual(state, tx.state)) return deny('invalid_state', true);
	if (!code) return deny('invalid_request', true);

	let identity;
	try {
		const idToken = await exchangeCodeForIdToken(config, code, tx.verifier);
		identity = await verifyIdToken(idToken, config, tx.nonce);
	} catch (error) {
		console.error(
			`OIDC callback verification failed: ${error instanceof Error ? error.message : String(error)}`
		);
		return deny('verification_failed', true);
	}

	const membership = resolveMembership(config.membershipFile, identity.sub);
	if (!membership) return deny('not_member', true);

	const now = Math.floor(Date.now() / 1000);
	const session = signToken(
		{
			sub: identity.sub,
			email: identity.email,
			email_verified: identity.emailVerified,
			name: identity.name,
			iat: now,
			exp: now + SESSION_TTL_SECONDS
		},
		config.sessionSecret
	);
	const location = sanitizeReturnTo(tx.returnTo);
	const headers = new Headers({
		location,
		'cache-control': 'no-store',
		'referrer-policy': 'no-referrer'
	});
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
	headers.append('set-cookie', clearCookie(AUTH_TX_COOKIE, '/auth', secure));
	return new Response(null, { status: 303, headers });
};
