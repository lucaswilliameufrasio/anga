export interface SessionPayload {
	sub: string;
	email: string | null;
	email_verified: boolean;
	name: string | null;
	iat: number;
	exp: number;
}

export interface StatePayload {
	state: string;
	nonce: string;
	verifier: string;
	returnTo: string;
	exp: number;
}

export type Membership =
	| { role: 'evaluator'; agentId: null; runs: null }
	| { role: 'participant'; agentId: string; runs: string[] };

export interface AuthUser {
	sub: string;
	email: string | null;
	email_verified: boolean;
	name: string | null;
}

export interface AuthContext {
	mode: 'local' | 'oidc';
	role: 'evaluator' | 'participant';
	agentId: string | null;
	runs: string[] | null;
	user: AuthUser | null;
	membership: Membership | null;
}

export type AuthResult =
	{ ok: true; context: AuthContext } | { ok: false; reason: 'unauthenticated' | 'not_member' };
