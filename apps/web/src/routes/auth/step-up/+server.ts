import type { RequestHandler } from './$types';
import { authenticate } from '#lib/server/auth.js';
import { buildAuthorizeUrl, createPkce, getAuthConfig, randomToken } from '#lib/server/oidc';
import {
	AUTH_TX_COOKIE,
	AUTH_TX_TTL_SECONDS,
	sanitizeReturnTo,
	serializeCookie,
	signToken
} from '#lib/server/session.js';

function redirect(location: string, headers?: HeadersInit): Response {
	return new Response(null, {
		status: 303,
		headers: { location, 'cache-control': 'no-store', ...headers }
	});
}

export const GET: RequestHandler = async ({ request, url }) => {
	const config = getAuthConfig();
	if (!config.enabled) return redirect('/');
	const returnTo = sanitizeReturnTo(url.searchParams.get('returnTo') ?? '/admin/members');
	const auth = authenticate(request.headers.get('cookie'), config);
	if (!auth.ok) {
		if (auth.reason === 'not_member') return redirect('/auth/denied?reason=not_member');
		return redirect(`/auth/login?returnTo=${encodeURIComponent(returnTo)}`);
	}
	if (auth.context.user?.mfa) return redirect(returnTo, { 'cache-control': 'no-store' });
	if (auth.context.membership === null) return redirect('/auth/denied?reason=not_member');

	const state = randomToken(32);
	const nonce = randomToken(24);
	const { verifier, challenge } = createPkce();
	let authorizeUrl: string;
	try {
		authorizeUrl = await buildAuthorizeUrl(config, state, nonce, challenge, {
			acrValues: 'mfa'
		});
	} catch (error) {
		console.error(
			`OIDC discovery failed: ${error instanceof Error ? error.message : String(error)}`
		);
		return redirect('/auth/denied?reason=idp_unavailable');
	}
	const tx = signToken(
		{
			state,
			nonce,
			verifier,
			returnTo,
			purpose: 'step_up',
			exp: Math.floor(Date.now() / 1000) + AUTH_TX_TTL_SECONDS
		},
		config.sessionSecret
	);
	const secure = config.redirectUri.startsWith('https://');
	return new Response(null, {
		status: 302,
		headers: {
			location: authorizeUrl,
			'cache-control': 'no-store',
			'set-cookie': serializeCookie(AUTH_TX_COOKIE, tx, {
				path: '/auth',
				httpOnly: true,
				sameSite: 'Lax',
				secure,
				maxAge: AUTH_TX_TTL_SECONDS
			})
		}
	});
};
