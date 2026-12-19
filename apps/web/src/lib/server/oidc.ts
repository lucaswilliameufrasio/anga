import { createHash, randomBytes } from 'node:crypto';
import type { JWK, JWTPayload } from 'jose';
import { AuthConfigError, getAuthConfig } from './config.js';
import type { AuthConfig } from './config.js';

export { AuthConfigError, getAuthConfig };

interface DiscoveryDocument {
	issuer: string;
	authorization_endpoint: string;
	token_endpoint: string;
	jwks_uri: string;
	revocation_endpoint?: string;
}

let discoveryCache: { issuer: string; document: DiscoveryDocument; at: number } | null = null;
const DISCOVERY_TTL_MS = 10 * 60 * 1000;

export async function getDiscovery(config: AuthConfig): Promise<DiscoveryDocument> {
	if (
		discoveryCache &&
		discoveryCache.issuer === config.issuer &&
		Date.now() - discoveryCache.at < DISCOVERY_TTL_MS
	) {
		return discoveryCache.document;
	}
	const response = await fetch(`${config.issuer}/.well-known/openid-configuration`, {
		headers: { accept: 'application/json' },
		signal: AbortSignal.timeout(10_000)
	});
	if (!response.ok) throw new Error(`discovery returned ${response.status}`);
	const raw: unknown = await response.json();
	const document = raw as Partial<DiscoveryDocument>;
	if (
		document.issuer !== config.issuer ||
		typeof document.authorization_endpoint !== 'string' ||
		typeof document.token_endpoint !== 'string' ||
		typeof document.jwks_uri !== 'string'
	) {
		throw new Error('invalid discovery document');
	}
	const valid: DiscoveryDocument = {
		issuer: document.issuer,
		authorization_endpoint: document.authorization_endpoint,
		token_endpoint: document.token_endpoint,
		jwks_uri: document.jwks_uri,
		revocation_endpoint: document.revocation_endpoint
	};
	discoveryCache = { issuer: config.issuer, document: valid, at: Date.now() };
	return valid;
}

interface JwkCacheEntry {
	key: CryptoKey | Uint8Array;
	alg: string;
}

let jwksCache: {
	uri: string;
	keys: Map<string, JwkCacheEntry>;
	at: number;
} | null = null;
const JWKS_TTL_MS = 10 * 60 * 1000;

async function loadJwks(uri: string): Promise<Map<string, JwkCacheEntry>> {
	const response = await fetch(uri, {
		headers: { accept: 'application/json' },
		signal: AbortSignal.timeout(10_000)
	});
	if (!response.ok) throw new Error(`JWKS returned ${response.status}`);
	const raw: unknown = await response.json();
	const keys = (raw as { keys?: unknown }).keys;
	if (!Array.isArray(keys)) throw new Error('invalid JWKS');
	const { importJWK } = await import('jose');
	const result = new Map<string, JwkCacheEntry>();
	for (const item of keys) {
		if (typeof item !== 'object' || item === null) continue;
		const jwk = item as JWK & { kid?: unknown; alg?: unknown; kty?: unknown };
		// Muira can publish AKP (ML-DSA-44) keys ahead of RSA; this BFF verifies RS256 only.
		if (jwk.kty !== 'RSA') continue;
		if (typeof jwk.kid !== 'string' || !jwk.kid) continue;
		if (typeof jwk.alg === 'string' && jwk.alg !== 'RS256') continue;
		try {
			const key = await importJWK(jwk, 'RS256');
			result.set(jwk.kid, { key, alg: 'RS256' });
		} catch {
			// Ignore keys this verifier cannot import.
		}
	}
	if (result.size === 0) throw new Error('JWKS has no usable RS256 RSA key');
	return result;
}

async function getJwk(
	uri: string,
	kid: string,
	forceRefresh = false
): Promise<JwkCacheEntry | null> {
	if (
		!forceRefresh &&
		jwksCache &&
		jwksCache.uri === uri &&
		Date.now() - jwksCache.at < JWKS_TTL_MS
	) {
		const hit = jwksCache.keys.get(kid);
		if (hit) return hit;
	}
	const keys = await loadJwks(uri);
	jwksCache = { uri, keys, at: Date.now() };
	const hit = keys.get(kid);
	if (hit) return hit;
	if (!forceRefresh) {
		const refreshed = await loadJwks(uri);
		jwksCache = { uri, keys: refreshed, at: Date.now() };
		return refreshed.get(kid) ?? null;
	}
	return null;
}

export interface VerifiedIdentity {
	sub: string;
	email: string | null;
	emailVerified: boolean;
	name: string | null;
	amr: string[];
}

export async function verifyIdToken(
	idToken: string,
	config: AuthConfig,
	expectedNonce: string | null = null
): Promise<VerifiedIdentity> {
	const { decodeProtectedHeader, jwtVerify } = await import('jose');
	const discovery = await getDiscovery(config);
	const header = decodeProtectedHeader(idToken);
	if (header.alg !== 'RS256') throw new Error('unexpected id_token alg');
	if (typeof header.kid !== 'string' || !header.kid) throw new Error('id_token missing kid');
	let jwk = await getJwk(discovery.jwks_uri, header.kid);
	if (!jwk) jwk = await getJwk(discovery.jwks_uri, header.kid, true);
	if (!jwk || jwk.alg !== 'RS256') throw new Error('unknown RS256 kid');
	const { payload } = await jwtVerify(idToken, jwk.key, {
		issuer: config.issuer,
		audience: config.clientId,
		algorithms: ['RS256'],
		clockTolerance: 30
	});
	if (
		expectedNonce !== null &&
		(typeof payload.nonce !== 'string' || payload.nonce !== expectedNonce)
	) {
		throw new Error('id_token nonce mismatch');
	}
	const sub = payload.sub;
	if (typeof sub !== 'string' || !sub) throw new Error('id_token missing sub');
	const email = typeof payload.email === 'string' && payload.email ? payload.email : null;
	const verifiedRaw = payload.email_verified;
	const emailVerified = verifiedRaw === true || verifiedRaw === 'true';
	const name = typeof payload.name === 'string' && payload.name ? payload.name : null;
	const amr = Array.isArray(payload.amr)
		? payload.amr.filter((value): value is string => typeof value === 'string')
		: [];
	return { sub, email, emailVerified, name, amr };
}

export function createPkce(): { verifier: string; challenge: string } {
	const verifier = randomBytes(48).toString('base64url');
	const challenge = createHash('sha256').update(verifier).digest('base64url');
	return { verifier, challenge };
}

export function randomToken(bytes = 32): string {
	return randomBytes(bytes).toString('base64url');
}

export async function buildAuthorizeUrl(
	config: AuthConfig,
	state: string,
	nonce: string,
	challenge: string,
	options: { acrValues?: string } = {}
): Promise<string> {
	const discovery = await getDiscovery(config);
	const url = new URL(discovery.authorization_endpoint);
	url.searchParams.set('response_type', 'code');
	url.searchParams.set('client_id', config.clientId);
	url.searchParams.set('redirect_uri', config.redirectUri);
	url.searchParams.set('scope', config.scopes);
	url.searchParams.set('state', state);
	url.searchParams.set('nonce', nonce);
	url.searchParams.set('code_challenge', challenge);
	url.searchParams.set('code_challenge_method', 'S256');
	if (options.acrValues) url.searchParams.set('acr_values', options.acrValues);
	return url.toString();
}

interface TokenResponse {
	id_token?: unknown;
	access_token?: unknown;
	refresh_token?: unknown;
	expires_in?: unknown;
	error?: unknown;
	error_description?: unknown;
}

export interface TokenSet {
	idToken: string;
	refreshToken: string | null;
}

async function tokenRequest(config: AuthConfig, form: URLSearchParams): Promise<TokenSet> {
	const discovery = await getDiscovery(config);
	const response = await fetch(discovery.token_endpoint, {
		method: 'POST',
		headers: {
			'content-type': 'application/x-www-form-urlencoded',
			accept: 'application/json'
		},
		body: form,
		signal: AbortSignal.timeout(10_000)
	});
	const raw: unknown = await response.json().catch(() => ({}));
	const data = raw as TokenResponse;
	if (!response.ok) {
		throw new Error(
			`token endpoint returned ${response.status}${typeof data.error === 'string' ? ` ${data.error}` : ''}`
		);
	}
	if (typeof data.id_token !== 'string' || !data.id_token) {
		throw new Error('token endpoint response missing id_token');
	}
	return {
		idToken: data.id_token,
		refreshToken:
			typeof data.refresh_token === 'string' && data.refresh_token ? data.refresh_token : null
	};
}

export async function exchangeCodeForTokens(
	config: AuthConfig,
	code: string,
	verifier: string
): Promise<TokenSet> {
	return tokenRequest(
		config,
		new URLSearchParams({
			grant_type: 'authorization_code',
			code,
			redirect_uri: config.redirectUri,
			client_id: config.clientId,
			client_secret: config.clientSecret,
			code_verifier: verifier
		})
	);
}

export async function refreshTokenSet(config: AuthConfig, refreshToken: string): Promise<TokenSet> {
	const tokens = await tokenRequest(
		config,
		new URLSearchParams({
			grant_type: 'refresh_token',
			refresh_token: refreshToken,
			client_id: config.clientId,
			client_secret: config.clientSecret
		})
	);
	if (!tokens.refreshToken) {
		throw new Error('token endpoint response missing rotated refresh_token');
	}
	return tokens;
}

export async function revokeRefreshToken(config: AuthConfig, refreshToken: string): Promise<void> {
	const discovery = await getDiscovery(config);
	if (!discovery.revocation_endpoint) return;
	const response = await fetch(discovery.revocation_endpoint, {
		method: 'POST',
		headers: {
			'content-type': 'application/x-www-form-urlencoded',
			accept: 'application/json'
		},
		body: new URLSearchParams({
			token: refreshToken,
			client_id: config.clientId,
			client_secret: config.clientSecret
		}),
		signal: AbortSignal.timeout(5_000)
	});
	if (!response.ok) throw new Error(`revocation endpoint returned ${response.status}`);
}

export type { JWTPayload };
