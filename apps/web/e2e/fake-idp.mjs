import http from 'node:http';
import process from 'node:process';
import { createHash, randomBytes } from 'node:crypto';
import { SignJWT, exportJWK, generateKeyPair } from 'jose';

const PORT = Number(process.env.PORT ?? 3998);
const CLIENT_ID = process.env.OIDC_CLIENT_ID ?? 'anga-e2e';
const CLIENT_SECRET = process.env.OIDC_CLIENT_SECRET ?? 'anga-e2e-secret';
const REDIRECT_URI = process.env.OIDC_REDIRECT_URI ?? 'http://127.0.0.1:3001/auth/callback';
const ISSUER = `http://127.0.0.1:${PORT}`;
const KID = 'anga-fake-idp-1';

const USERS = {
	evaluator: {
		sub: 'sub-evaluator',
		email: 'evaluator@anga.test',
		name: 'Ava Evaluator'
	},
	participant: {
		sub: 'sub-participant',
		email: 'participant@anga.test',
		name: 'Carla Participant'
	}
};

const { publicKey, privateKey } = await generateKeyPair('RS256', { extractable: true });
const publicJwk = { ...(await exportJWK(publicKey)), kid: KID, alg: 'RS256', use: 'sig' };

/** @type {Map<string, any>} */
const codes = new Map();
/** @type {Map<string, any>} */
const refreshTokens = new Map();

/**
 * @param {import('node:http').ServerResponse} res
 * @param {number} status
 * @param {unknown} body
 */
function sendJson(res, status, body) {
	const payload = Buffer.from(JSON.stringify(body));
	res.writeHead(status, {
		'content-type': 'application/json',
		'cache-control': 'no-store',
		'content-length': payload.length
	});
	res.end(payload);
}

/** @param {string | undefined} header */
function parseCookies(header) {
	/** @type {Record<string, string>} */
	const out = {};
	for (const part of (header ?? '').split(';')) {
		const index = part.indexOf('=');
		if (index === -1) continue;
		out[part.slice(0, index).trim()] = decodeURIComponent(part.slice(index + 1).trim());
	}
	return out;
}

/**
 * @param {import('node:http').IncomingMessage} req
 * @returns {Promise<string>}
 */
function parseBody(req) {
	return new Promise((resolve, reject) => {
		/** @type {Buffer[]} */
		const chunks = [];
		req.on('data', (chunk) => {
			chunks.push(/** @type {Buffer} */ (chunk));
		});
		req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')));
		req.on('error', reject);
	});
}

/**
 * @param {import('node:http').ServerResponse} res
 * @param {object} options
 * @param {any} options.user
 * @param {string[]} options.amr
 * @param {string | null} [options.nonce]
 * @param {boolean} [options.badNonce]
 * @param {string | null} [options.family]
 */
async function issueTokens(res, { user, amr, nonce = null, badNonce = false, family = null }) {
	const now = Math.floor(Date.now() / 1000);
	const nonceValue = badNonce ? 'wrong-nonce' : nonce;
	const claims = {
		sub: user.sub,
		email: user.email,
		email_verified: true,
		name: user.name,
		amr
	};
	const idToken = await new SignJWT({ ...claims, ...(nonceValue ? { nonce: nonceValue } : {}) })
		.setProtectedHeader({ alg: 'RS256', kid: KID, typ: 'JWT' })
		.setIssuer(ISSUER)
		.setAudience(CLIENT_ID)
		.setIssuedAt(now)
		.setExpirationTime(now + 3600)
		.sign(privateKey);
	const accessToken = await new SignJWT({ ...claims, token_use: 'access' })
		.setProtectedHeader({ alg: 'RS256', kid: KID, typ: 'JWT' })
		.setIssuer(ISSUER)
		.setAudience(CLIENT_ID)
		.setIssuedAt(now)
		.setExpirationTime(now + 3600)
		.sign(privateKey);
	const refreshToken = randomBytes(32).toString('base64url');
	const tokenFamily = family ?? randomBytes(8).toString('base64url');
	refreshTokens.set(refreshToken, {
		user,
		amr,
		family: tokenFamily,
		used: false,
		revoked: false,
		expiresAt: Date.now() + 30 * 24 * 60 * 60 * 1000
	});
	sendJson(res, 200, {
		access_token: accessToken,
		token_type: 'Bearer',
		expires_in: 3600,
		refresh_token: refreshToken,
		id_token: idToken
	});
}

const server = http.createServer(async (req, res) => {
	let url;
	try {
		url = new URL(req.url ?? '/', ISSUER);
	} catch {
		sendJson(res, 400, { error: 'bad_request' });
		return;
	}

	if (req.method === 'GET' && url.pathname === '/health') {
		sendJson(res, 200, { ok: true });
		return;
	}

	if (req.method === 'GET' && url.pathname === '/.well-known/openid-configuration') {
		sendJson(res, 200, {
			issuer: ISSUER,
			authorization_endpoint: `${ISSUER}/oauth/authorize`,
			token_endpoint: `${ISSUER}/oauth/token`,
			revocation_endpoint: `${ISSUER}/oauth/revoke`,
			jwks_uri: `${ISSUER}/oauth/jwks.json`,
			response_types_supported: ['code'],
			subject_types_supported: ['public'],
			id_token_signing_alg_values_supported: ['RS256'],
			scopes_supported: ['openid', 'profile', 'email'],
			token_endpoint_auth_methods_supported: ['client_secret_post', 'client_secret_basic'],
			code_challenge_methods_supported: ['S256'],
			acr_values_supported: ['mfa']
		});
		return;
	}

	if (req.method === 'GET' && url.pathname === '/oauth/jwks.json') {
		sendJson(res, 200, { keys: [publicJwk] });
		return;
	}

	if (req.method === 'GET' && url.pathname === '/oauth/authorize') {
		const params = url.searchParams;
		const clientId = params.get('client_id');
		const redirectUri = params.get('redirect_uri');
		const state = params.get('state');
		const nonce = params.get('nonce');
		const challenge = params.get('code_challenge');
		const method = params.get('code_challenge_method');
		const responseType = params.get('response_type');
		if (
			clientId !== CLIENT_ID ||
			redirectUri !== REDIRECT_URI ||
			responseType !== 'code' ||
			!state ||
			!nonce ||
			!challenge ||
			method !== 'S256'
		) {
			sendJson(res, 400, { error: 'invalid_request' });
			return;
		}

		const loginAs = params.get('login_as');
		if (loginAs === 'evaluator' || loginAs === 'participant') {
			const code = randomBytes(24).toString('base64url');
			const cookies = parseCookies(req.headers.cookie);
			const acrValues = (params.get('acr_values') ?? '').split(/\s+/);
			const amr = ['pwd'];
			if (
				(acrValues.includes('mfa') || cookies.fake_idp_mfa === '1') &&
				cookies.fake_idp_no_mfa !== '1'
			) {
				amr.push('mfa');
			}
			codes.set(code, {
				user: USERS[loginAs],
				redirectUri,
				challenge,
				nonce,
				state,
				amr,
				expiresAt: Date.now() + 60_000,
				badNonce: cookies.fake_idp_bad_nonce === '1'
			});
			const location = new URL(redirectUri);
			location.searchParams.set('code', code);
			location.searchParams.set('state', state);
			res.writeHead(302, { location: location.toString(), 'cache-control': 'no-store' });
			res.end();
			return;
		}

		const evaluatorHref = new URL(url.toString());
		evaluatorHref.searchParams.set('login_as', 'evaluator');
		const participantHref = new URL(url.toString());
		participantHref.searchParams.set('login_as', 'participant');
		const html = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Fake Muira login</title>
<style>
body { margin:0; min-height:100vh; display:grid; place-items:center; background:#0b1220; color:#eef2f7; font-family: system-ui, sans-serif; }
main { width:min(420px, calc(100vw - 32px)); padding:28px; border-radius:16px; background:#121c2c; border:1px solid #26364d; display:grid; gap:12px; }
h1 { margin:0; font-size:22px; }
p { margin:0 0 6px; color:#aebdcc; }
a { min-height:44px; display:flex; align-items:center; justify-content:center; border-radius:10px; background:#ff7a59; color:#200c06; font-weight:700; text-decoration:none; }
a.secondary { background:#22324a; color:#eef2f7; }
</style>
</head>
<body>
<main>
<h1>Fake Muira</h1>
<p>Choose how to sign in to Angá.</p>
<a data-role="evaluator" href="${evaluatorHref.toString()}">Enter as Evaluator</a>
<a class="secondary" data-role="participant" href="${participantHref.toString()}">Enter as Participant</a>
</main>
</body>
</html>`;
		res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' });
		res.end(html);
		return;
	}

	if (req.method === 'POST' && url.pathname === '/oauth/token') {
		const raw = await parseBody(req);
		const form = new URLSearchParams(raw);
		const clientId = form.get('client_id');
		const clientSecret = form.get('client_secret');
		if (clientId !== CLIENT_ID || clientSecret !== CLIENT_SECRET) {
			sendJson(res, 401, { error: 'invalid_client' });
			return;
		}
		if (form.get('grant_type') === 'authorization_code') {
			const code = form.get('code') ?? '';
			const entry = codes.get(code);
			if (
				!entry ||
				entry.expiresAt < Date.now() ||
				form.get('redirect_uri') !== entry.redirectUri
			) {
				sendJson(res, 400, { error: 'invalid_grant' });
				return;
			}
			codes.delete(code);
			const verifier = form.get('code_verifier') ?? '';
			const computed = createHash('sha256').update(verifier).digest('base64url');
			if (computed !== entry.challenge) {
				sendJson(res, 400, { error: 'invalid_grant', error_description: 'pkce' });
				return;
			}
			await issueTokens(res, {
				user: entry.user,
				amr: entry.amr,
				nonce: entry.nonce,
				badNonce: entry.badNonce
			});
			return;
		}
		if (form.get('grant_type') === 'refresh_token') {
			const value = form.get('refresh_token') ?? '';
			const entry = refreshTokens.get(value);
			if (!entry || entry.revoked || entry.expiresAt < Date.now()) {
				sendJson(res, 400, { error: 'invalid_grant' });
				return;
			}
			if (entry.used) {
				for (const item of refreshTokens.values()) {
					if (item.family === entry.family) item.revoked = true;
				}
				sendJson(res, 400, { error: 'invalid_grant', error_description: 'reused' });
				return;
			}
			entry.used = true;
			await issueTokens(res, {
				user: entry.user,
				amr: entry.amr,
				family: entry.family
			});
			return;
		}
		sendJson(res, 400, { error: 'unsupported_grant_type' });
		return;
	}

	if (req.method === 'POST' && url.pathname === '/oauth/revoke') {
		const raw = await parseBody(req);
		const form = new URLSearchParams(raw);
		if (form.get('client_id') !== CLIENT_ID || form.get('client_secret') !== CLIENT_SECRET) {
			sendJson(res, 401, { error: 'invalid_client' });
			return;
		}
		const entry = refreshTokens.get(form.get('token') ?? '');
		if (entry) {
			for (const item of refreshTokens.values()) {
				if (item.family === entry.family) item.revoked = true;
			}
		}
		sendJson(res, 200, { ok: true });
		return;
	}

	sendJson(res, 404, { error: 'not_found' });
});

server.listen(PORT, '127.0.0.1', () => {
	console.log(`Fake IdP listening on ${ISSUER}`);
});

function shutdown() {
	server.close(() => process.exit(0));
	setTimeout(() => process.exit(0), 1500).unref();
}
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
