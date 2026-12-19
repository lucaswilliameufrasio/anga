import { SESSION_COOKIE, parseCookies, verifyToken } from './session.js';
import { resolveMembershipFromConfig } from './membership-store.js';

/**
 * @typedef {import('./config.js').AuthConfig} AuthConfig
 * @typedef {import('./membership.js').Membership} Membership
 *
 * @typedef {Object} UserContext
 * @property {string} sub
 * @property {string | null} email
 * @property {boolean} email_verified
 * @property {string | null} name
 * @property {boolean} mfa
 *
 * @typedef {Object} AuthContext
 * @property {'local' | 'oidc'} mode
 * @property {'evaluator' | 'participant'} role
 * @property {string | null} agentId
 * @property {string[] | null} runs
 * @property {UserContext | null} user
 * @property {Membership | null} membership
 *
 * @typedef {{ok: true, context: AuthContext} | {ok: false, reason: 'unauthenticated' | 'not_member'}} AuthResult
 */

/**
 * @param {string | undefined} hostname
 * @returns {boolean}
 */
export function isLoopbackHostname(hostname) {
	if (!hostname) return false;
	const value = hostname.toLowerCase();
	return value === 'localhost' || value === '127.0.0.1' || value === '::1' || value === '[::1]';
}

/**
 * @param {string | null | undefined} hostHeader
 * @returns {boolean}
 */
export function isLoopbackHost(hostHeader) {
	if (!hostHeader) return false;
	try {
		return isLoopbackHostname(new URL(`http://${hostHeader}`).hostname);
	} catch {
		return false;
	}
}

/**
 * Normalize a Host header or URL host for comparison. Default ports are
 * discarded so `localhost` and `localhost:80` match on http.
 *
 * @param {string} hostHeader
 * @param {string} scheme
 * @returns {string | null}
 */
function normalizedHost(hostHeader, scheme) {
	try {
		const url = new URL(`${scheme}://${hostHeader}`);
		return url.host;
	} catch {
		return null;
	}
}

/**
 * Enforce same-origin browser requests when an Origin header is present.
 * Non-browser clients (no Origin) are accepted; this is CSRF protection, not
 * authentication.
 *
 * @param {string | null | undefined} origin
 * @param {string | null | undefined} hostHeader
 * @param {string} [configuredOrigin]
 * @returns {boolean}
 */
export function isAllowedOrigin(origin, hostHeader, configuredOrigin) {
	if (!origin) return true;
	let parsed;
	try {
		parsed = new URL(origin);
	} catch {
		return false;
	}
	if (configuredOrigin) {
		try {
			return parsed.origin === new URL(configuredOrigin).origin;
		} catch {
			return false;
		}
	}
	if (!hostHeader) return false;
	const expected = normalizedHost(hostHeader, parsed.protocol.replace(/:$/, ''));
	return expected !== null && parsed.host === expected;
}

/**
 * Resolve the request identity, signed session and current membership.
 *
 * @param {string | null | undefined} cookieHeader
 * @param {AuthConfig} config
 * @returns {AuthResult}
 */
export function authenticate(cookieHeader, config) {
	if (!config.enabled) {
		return {
			ok: true,
			context: {
				mode: 'local',
				role: 'evaluator',
				agentId: null,
				runs: null,
				user: null,
				membership: null
			}
		};
	}
	const cookies = parseCookies(cookieHeader ?? null);
	const token = cookies[SESSION_COOKIE];
	const payload = verifyToken(token, config.sessionSecret);
	if (
		!payload ||
		typeof payload.sub !== 'string' ||
		!payload.sub ||
		typeof payload.iat !== 'number' ||
		typeof payload.exp !== 'number'
	) {
		return { ok: false, reason: 'unauthenticated' };
	}
	const membership = resolveMembershipFromConfig(config, payload.sub);
	if (!membership) {
		return { ok: false, reason: 'not_member' };
	}
	/** @type {UserContext} */
	const user = {
		sub: payload.sub,
		email: typeof payload.email === 'string' ? payload.email : null,
		email_verified: payload.email_verified === true,
		name: typeof payload.name === 'string' ? payload.name : null,
		mfa: payload.mfa === true
	};
	return {
		ok: true,
		context: {
			mode: 'oidc',
			role: membership.role,
			agentId: membership.agentId,
			runs: membership.runs,
			user,
			membership
		}
	};
}

/**
 * Validate configuration that must fail fast when the production server starts.
 *
 * @param {AuthConfig} config
 * @returns {string[]}
 */
export function startupConfigErrors(config) {
	/** @type {string[]} */
	const errors = [];
	if (!config.enabled) return errors;
	if (!config.origin) errors.push('ORIGIN is required in OIDC mode');
	return errors;
}
