/**
 * Single-flight token refresh. Concurrent browser requests that all discover
 * an expired session cookie carry the same refresh token; without this guard
 * each handler would rotate it at the issuer, and rotating-token reuse
 * detection would revoke the whole family. Only in-flight calls are shared:
 * once a rotation completes, replaying the old token must still be rejected
 * by the issuer.
 *
 * @typedef {import('./oidc').TokenSet} TokenSet
 */

/** @type {Map<string, Promise<TokenSet>>} */
const inFlight = new Map();

/**
 * @param {import('./config.js').AuthConfig} config
 * @param {string} refreshToken
 * @param {(config: import('./config.js').AuthConfig, refreshToken: string) => Promise<TokenSet>} exchange
 * @returns {Promise<TokenSet>}
 */
export function refreshTokenSetOnce(config, refreshToken, exchange) {
	const key = `${config.issuer}|${refreshToken}`;
	const existing = inFlight.get(key);
	if (existing) return existing;
	const pending = exchange(config, refreshToken).finally(() => {
		inFlight.delete(key);
	});
	inFlight.set(key, pending);
	return pending;
}
