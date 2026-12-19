export class AuthConfigError extends Error {}

/**
 * @typedef {Object} AuthConfig
 * @property {boolean} enabled
 * @property {string} issuer
 * @property {string} clientId
 * @property {string} clientSecret
 * @property {string} redirectUri
 * @property {string} sessionSecret
 * @property {string} membershipFile
 * @property {string} membershipDb
 * @property {string} scopes
 * @property {string} origin
 */

/** @returns {AuthConfig} */
export function getAuthConfig() {
	const enabled = (process.env.AUTH_MODE ?? 'local') === 'oidc';
	const origin = (process.env.ORIGIN ?? '').replace(/\/+$/, '');
	if (!enabled) {
		return {
			enabled: false,
			issuer: '',
			clientId: '',
			clientSecret: '',
			redirectUri: '',
			sessionSecret: '',
			membershipFile: '',
			membershipDb: '',
			scopes: 'openid profile email',
			origin
		};
	}
	const issuer = (process.env.OIDC_ISSUER ?? '').replace(/\/+$/, '');
	const clientId = process.env.OIDC_CLIENT_ID ?? '';
	const clientSecret = process.env.OIDC_CLIENT_SECRET ?? '';
	const redirectUri = process.env.OIDC_REDIRECT_URI ?? '';
	const sessionSecret = process.env.SESSION_SECRET ?? '';
	const membershipFile = process.env.ANGA_MEMBERSHIP_FILE ?? '';
	const membershipDb = process.env.ANGA_MEMBERSHIP_DB ?? '';
	const scopes = process.env.OIDC_SCOPES ?? 'openid profile email';
	const missing = [
		!issuer && 'OIDC_ISSUER',
		!clientId && 'OIDC_CLIENT_ID',
		!clientSecret && 'OIDC_CLIENT_SECRET',
		!redirectUri && 'OIDC_REDIRECT_URI',
		!sessionSecret && 'SESSION_SECRET',
		!membershipFile && !membershipDb && 'ANGA_MEMBERSHIP_FILE or ANGA_MEMBERSHIP_DB'
	].filter(Boolean);
	if (missing.length > 0) {
		throw new AuthConfigError(`missing OIDC configuration: ${missing.join(', ')}`);
	}
	if (!/^https?:\/\//.test(issuer) || !/^https?:\/\//.test(redirectUri)) {
		throw new AuthConfigError('OIDC_ISSUER and OIDC_REDIRECT_URI must be absolute URLs');
	}
	if (sessionSecret.length < 32) {
		throw new AuthConfigError('SESSION_SECRET must be at least 32 characters');
	}
	return {
		enabled: true,
		issuer,
		clientId,
		clientSecret,
		redirectUri,
		sessionSecret,
		membershipFile,
		membershipDb,
		scopes,
		origin
	};
}
