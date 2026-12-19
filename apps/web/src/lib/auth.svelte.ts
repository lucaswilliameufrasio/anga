import { browser } from '$app/env';

export interface AuthUser {
	sub: string;
	email: string | null;
	email_verified: boolean;
	name: string | null;
	mfa: boolean;
}

export interface AuthMembership {
	role: 'evaluator' | 'participant';
	agentId: string | null;
	runs: string[] | null;
}

export interface AuthState {
	loaded: boolean;
	mode: 'local' | 'oidc';
	authenticated: boolean;
	user: AuthUser | null;
	membership: AuthMembership | null;
}

export const auth = $state<AuthState>({
	loaded: false,
	mode: 'local',
	authenticated: false,
	user: null,
	membership: null
});

let started = false;

export async function loadAuth(force = false): Promise<void> {
	if (!browser) return;
	if (started && !force) return;
	started = true;
	const apply = (data: {
		mode?: 'local' | 'oidc';
		authenticated?: boolean;
		user?: AuthUser | null;
		membership?: AuthMembership | null;
	}) => {
		auth.mode = data.mode === 'oidc' ? 'oidc' : 'local';
		auth.authenticated = data.authenticated === true;
		auth.user = data.user ?? null;
		auth.membership = data.membership ?? null;
	};
	try {
		let response: Response;
		try {
			response = await fetch('/auth/session', {
				credentials: 'same-origin',
				headers: { accept: 'application/json' }
			});
		} catch {
			return;
		}
		if (response.status === 401) {
			const refreshed = await fetch('/auth/refresh', {
				method: 'POST',
				credentials: 'same-origin',
				headers: { accept: 'application/json', 'content-type': 'application/json' },
				body: '{}'
			}).catch(() => null);
			if (refreshed?.ok) {
				apply((await refreshed.json()) as Parameters<typeof apply>[0]);
				return;
			}
			auth.mode = 'oidc';
			auth.authenticated = false;
			auth.user = null;
			auth.membership = null;
			return;
		}
		if (!response.ok) {
			auth.mode = 'oidc';
			auth.authenticated = false;
			auth.user = null;
			auth.membership = null;
			return;
		}
		apply((await response.json()) as Parameters<typeof apply>[0]);
	} catch {
		// Leave the local-mode defaults if the session endpoint is unreachable.
	} finally {
		auth.loaded = true;
	}
}
