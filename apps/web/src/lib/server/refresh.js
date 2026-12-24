/**
 * Shared token refresh. Browser requests that discover the same expired
 * session carry the same refresh token, either at once or slightly late (a
 * page poll sent just before the rotated cookie arrives). Rotating it again
 * would trip the issuer's reuse detection, revoke the whole family and sign
 * the person out. In-flight exchanges are therefore shared, and a successful
 * result is kept for a short grace period. After it, replaying the old token
 * goes to the issuer, which must reject it. Failures are never kept, and
 * signing out drops the kept results at once.
 *
 * @typedef {import('./oidc').TokenSet} TokenSet
 */

export const REFRESH_GRACE_MS = 10_000;

/** @type {Map<string, { pending: Promise<TokenSet>, next: string | null }>} */
const exchanges = new Map();

/**
 * @param {import('./config.js').AuthConfig} config
 * @param {string} refreshToken
 */
function keyOf(config, refreshToken) {
	return `${config.issuer}|${refreshToken}`;
}

/**
 * @param {import('./config.js').AuthConfig} config
 * @param {string} refreshToken
 * @param {(config: import('./config.js').AuthConfig, refreshToken: string) => Promise<TokenSet>} exchange
 * @param {number} [graceMs]
 * @returns {Promise<TokenSet>}
 */
export function refreshTokenSetOnce(config, refreshToken, exchange, graceMs = REFRESH_GRACE_MS) {
	const key = keyOf(config, refreshToken);
	const existing = exchanges.get(key);
	if (existing) return existing.pending;
	/** @type {{ pending: Promise<TokenSet>, next: string | null }} */
	const entry = { pending: exchange(config, refreshToken), next: null };
	const drop = () => {
		if (exchanges.get(key) === entry) exchanges.delete(key);
	};
	exchanges.set(key, entry);
	entry.pending.then((tokens) => {
		entry.next = tokens.refreshToken ? keyOf(config, tokens.refreshToken) : null;
		setTimeout(drop, graceMs).unref();
	}, drop);
	return entry.pending;
}

/**
 * Forget every kept exchange of the rotation chain that contains the token, so
 * no older cookie can restore a session after sign-out.
 *
 * @param {import('./config.js').AuthConfig} config
 * @param {string} refreshToken
 */
export function forgetRefresh(config, refreshToken) {
	const chain = new Set([keyOf(config, refreshToken)]);
	for (let size = 0; size !== chain.size;) {
		size = chain.size;
		for (const [key, entry] of exchanges) {
			if (entry.next === null) continue;
			if (chain.has(key)) chain.add(entry.next);
			if (chain.has(entry.next)) chain.add(key);
		}
	}
	for (const key of chain) exchanges.delete(key);
}
