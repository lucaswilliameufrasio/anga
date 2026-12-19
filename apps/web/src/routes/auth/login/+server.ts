import type { RequestHandler } from './$types';
import { getAuthConfig, buildAuthorizeUrl, createPkce, randomToken } from '#lib/server/oidc';
import {
	AUTH_TX_COOKIE,
	AUTH_TX_TTL_SECONDS,
	serializeCookie,
	sanitizeReturnTo,
	signToken
} from '#lib/server/session.js';

function redirectTo(location: string, headers?: HeadersInit): Response {
	return new Response(null, {
		status: 303,
		headers: { location, 'cache-control': 'no-store', ...headers }
	});
}

export const GET: RequestHandler = async ({ url }) => {
	const config = getAuthConfig();
	if (!config.enabled) return redirectTo('/');

	let authorizeUrl: string;
	const state = randomToken(32);
	const nonce = randomToken(24);
	const { verifier, challenge } = createPkce();
	try {
		authorizeUrl = await buildAuthorizeUrl(config, state, nonce, challenge);
	} catch (error) {
		console.error(
			`OIDC discovery failed: ${error instanceof Error ? error.message : String(error)}`
		);
		return redirectTo('/auth/denied?reason=idp_unavailable');
	}

	const tx = signToken(
		{
			state,
			nonce,
			verifier,
			returnTo: sanitizeReturnTo(url.searchParams.get('returnTo')),
			exp: Math.floor(Date.now() / 1000) + AUTH_TX_TTL_SECONDS
		},
		config.sessionSecret
	);
	const secure = config.redirectUri.startsWith('https://');
	const cookie = serializeCookie(AUTH_TX_COOKIE, tx, {
		path: '/auth',
		httpOnly: true,
		sameSite: 'Lax',
		secure,
		maxAge: AUTH_TX_TTL_SECONDS
	});
	return new Response(null, {
		status: 302,
		headers: {
			location: authorizeUrl,
			'cache-control': 'no-store',
			'set-cookie': cookie
		}
	});
};
