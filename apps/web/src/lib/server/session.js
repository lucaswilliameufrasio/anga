import {
	createCipheriv,
	createDecipheriv,
	createHash,
	createHmac,
	randomBytes,
	timingSafeEqual
} from 'node:crypto';

export const SESSION_COOKIE = 'anga_session';
export const AUTH_TX_COOKIE = 'anga_auth_tx';
export const REFRESH_COOKIE = 'anga_refresh';
export const SESSION_TTL_SECONDS = 8 * 60 * 60;
export const AUTH_TX_TTL_SECONDS = 10 * 60;
export const REFRESH_TTL_SECONDS = 30 * 24 * 60 * 60;

/**
 * @typedef {Object} SessionPayload
 * @property {string} sub
 * @property {string | null} email
 * @property {boolean} email_verified
 * @property {string | null} name
 * @property {number} iat
 * @property {number} exp
 */

/**
 * @typedef {Object} StatePayload
 * @property {string} state
 * @property {string} nonce
 * @property {string} verifier
 * @property {string} returnTo
 * @property {number} exp
 */

/**
 * @param {object} payload
 * @param {string} secret
 * @returns {string}
 */
export function signToken(payload, secret) {
	const body = Buffer.from(JSON.stringify(payload), 'utf8').toString('base64url');
	const signature = createHmac('sha256', secret).update(body).digest('base64url');
	return `${body}.${signature}`;
}

/**
 * @param {string | undefined} token
 * @param {string} secret
 * @returns {Record<string, unknown> | null}
 */
export function verifyToken(token, secret) {
	if (!token) return null;
	const parts = token.split('.');
	if (parts.length !== 2) return null;
	const [body, signature] = parts;
	const expected = createHmac('sha256', secret).update(body).digest('base64url');
	const givenBuffer = Buffer.from(signature, 'utf8');
	const expectedBuffer = Buffer.from(expected, 'utf8');
	if (givenBuffer.length !== expectedBuffer.length) return null;
	if (!timingSafeEqual(givenBuffer, expectedBuffer)) return null;
	try {
		const decoded = /** @type {unknown} */ (
			JSON.parse(Buffer.from(body, 'base64url').toString('utf8'))
		);
		if (typeof decoded !== 'object' || decoded === null) return null;
		const record = /** @type {Record<string, unknown>} */ (decoded);
		if (typeof record.exp !== 'number' || record.exp <= Math.floor(Date.now() / 1000)) {
			return null;
		}
		return record;
	} catch {
		return null;
	}
}

/**
 * @param {string | null} header
 * @returns {Record<string, string>}
 */
export function parseCookies(header) {
	/** @type {Record<string, string>} */
	const result = {};
	if (!header) return result;
	for (const part of header.split(';')) {
		const index = part.indexOf('=');
		if (index === -1) continue;
		const key = part.slice(0, index).trim();
		const value = part.slice(index + 1).trim();
		if (!key) continue;
		try {
			result[key] = decodeURIComponent(value);
		} catch {
			result[key] = value;
		}
	}
	return result;
}

/**
 * @typedef {Object} CookieOptions
 * @property {boolean} [httpOnly]
 * @property {boolean} [secure]
 * @property {'Lax' | 'Strict' | 'None'} [sameSite]
 * @property {string} [path]
 * @property {number} [maxAge]
 */

/**
 * @param {string} name
 * @param {string} value
 * @param {CookieOptions} options
 * @returns {string}
 */
export function serializeCookie(name, value, options) {
	const parts = [`${name}=${encodeURIComponent(value)}`];
	parts.push(`Path=${options.path ?? '/'}`);
	if (options.httpOnly !== false) parts.push('HttpOnly');
	if (options.secure) parts.push('Secure');
	parts.push(`SameSite=${options.sameSite ?? 'Lax'}`);
	if (options.maxAge !== undefined) parts.push(`Max-Age=${options.maxAge}`);
	return parts.join('; ');
}

/**
 * @param {string} name
 * @param {string} path
 * @param {boolean} secure
 * @returns {string}
 */
export function clearCookie(name, path, secure) {
	return serializeCookie(name, '', { path, maxAge: 0, secure });
}

/**
 * @param {string | null | undefined} value
 * @returns {string}
 */
export function sanitizeReturnTo(value) {
	if (!value || !value.startsWith('/') || value.startsWith('//')) return '/';
	if (value.includes('\\') || /[\r\n\t]/.test(value)) return '/';
	if (value.startsWith('/auth/')) return '/';
	return value;
}

/**
 * @param {string} a
 * @param {string} b
 * @returns {boolean}
 */
export function safeEqual(a, b) {
	const left = Buffer.from(a, 'utf8');
	const right = Buffer.from(b, 'utf8');
	if (left.length !== right.length) return false;
	return timingSafeEqual(left, right);
}

/**
 * @param {string} secret
 * @returns {Buffer}
 */
function refreshKey(secret) {
	return createHash('sha256').update(`anga-refresh:${secret}`).digest();
}

/**
 * Encrypt the rotating refresh token for the HttpOnly cookie. AES-256-GCM
 * provides integrity and confidentiality; the payload is never readable by
 * the browser.
 *
 * @param {{token: string, sub: string, exp: number}} payload
 * @param {string} secret
 * @returns {string}
 */
export function encryptRefreshToken(payload, secret) {
	const iv = randomBytes(12);
	const cipher = createCipheriv('aes-256-gcm', refreshKey(secret), iv);
	const encrypted = Buffer.concat([cipher.update(JSON.stringify(payload), 'utf8'), cipher.final()]);
	const tag = cipher.getAuthTag();
	return `${iv.toString('base64url')}.${encrypted.toString('base64url')}.${tag.toString('base64url')}`;
}

/**
 * @param {string | undefined} value
 * @param {string} secret
 * @returns {{token: string, sub: string, exp: number} | null}
 */
export function decryptRefreshToken(value, secret) {
	if (!value) return null;
	const parts = value.split('.');
	if (parts.length !== 3) return null;
	try {
		const decipher = createDecipheriv(
			'aes-256-gcm',
			refreshKey(secret),
			Buffer.from(parts[0], 'base64url')
		);
		decipher.setAuthTag(Buffer.from(parts[2], 'base64url'));
		const raw = Buffer.concat([
			decipher.update(Buffer.from(parts[1], 'base64url')),
			decipher.final()
		]);
		const decoded = /** @type {unknown} */ (JSON.parse(raw.toString('utf8')));
		if (typeof decoded !== 'object' || decoded === null) return null;
		const record = /** @type {Record<string, unknown>} */ (decoded);
		if (
			typeof record.token !== 'string' ||
			!record.token ||
			typeof record.sub !== 'string' ||
			!record.sub ||
			typeof record.exp !== 'number' ||
			record.exp <= Math.floor(Date.now() / 1000)
		) {
			return null;
		}
		return { token: record.token, sub: record.sub, exp: record.exp };
	} catch {
		return null;
	}
}
