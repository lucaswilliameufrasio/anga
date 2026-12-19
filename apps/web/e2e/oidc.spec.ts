import { test, expect, type Page, type APIRequestContext } from '@playwright/test';

const IDP_ORIGIN = process.env.E2E_IDP_ORIGIN ?? 'http://127.0.0.1:3998';
const BASE_URL = process.env.E2E_BASE_URL ?? 'http://127.0.0.1:3001';

const RUNS = ['fd-receipt-py', 'fd-receipt-rs', 'fd-rumor-py', 'fd-rumor-rs'];

async function signIn(page: Page, role: 'evaluator' | 'participant') {
	await page.goto('/');
	await expect(page).toHaveURL(new RegExp(`^${IDP_ORIGIN}/oauth/authorize`));
	await page.locator(`[data-role="${role}"]`).click();
}

async function apiPost<T>(
	request: APIRequestContext,
	engine: 'python' | 'rust',
	path: string,
	body: Record<string, unknown>
): Promise<{ status: number; data: T }> {
	const response = await request.post(`/api/engine/${engine}/${path}`, {
		headers: { 'content-type': 'application/json' },
		data: body
	});
	const text = await response.text();
	return { status: response.status(), data: (text ? JSON.parse(text) : null) as T };
}

test('OIDC login, logout, roles and participant-restricted views', async ({ page }) => {
	test.setTimeout(120_000);
	const errors: string[] = [];
	page.on('pageerror', (error) => errors.push(`pageerror: ${error.message}`));
	page.on('console', (message) => {
		if (message.type() !== 'error') return;
		if (message.text().startsWith('Failed to load resource:')) return;
		if (
			message.text().includes('WebSocket connection to') &&
			message.text().includes('/runs/live-other-py/stream/ws') &&
			message.text().includes('403')
		) {
			return;
		}
		errors.push(`console: ${message.text()}`);
	});

	// Evaluator signs in through the fake Muira login page and seeds demo runs.
	await signIn(page, 'evaluator');
	await expect(page).toHaveURL(new RegExp(`^${BASE_URL}/$`));
	await expect(page.locator('.auth-chip')).toContainText('Ava Evaluator');
	await expect(page.locator('.auth-chip')).toContainText('avaliador');
	const prepare = page.getByRole('button', { name: /Preparar experimento/ });
	if (await prepare.isVisible()) {
		await prepare.click();
	}
	await expect(page.locator('.inspector .name')).toBeVisible({ timeout: 30_000 });
	await expect(page.locator('.inspector .name')).toHaveText('Carlos');
	await expect(page.locator('.switch a')).toHaveCount(2);

	const evaluatorSession = await page.request.get('/auth/session');
	expect(evaluatorSession.status()).toBe(200);
	const evaluatorBody = (await evaluatorSession.json()) as {
		mode: string;
		authenticated: boolean;
		user: { email: string };
		membership: { role: string; runs: string[] | null };
	};
	expect(evaluatorBody.mode).toBe('oidc');
	expect(evaluatorBody.authenticated).toBe(true);
	expect(evaluatorBody.user.email).toBe('evaluator@anga.test');
	expect(evaluatorBody.membership.role).toBe('evaluator');
	expect(evaluatorBody.membership.runs).toBeNull();

	// Evaluator sees all agents and evaluator metadata, and can open the Lab.
	const fullState = await apiPost<{ agents: Array<{ agent_id: string }> }>(
		page.request,
		'python',
		'runs/fd-receipt-py/state',
		{ version: 1, run_id: 'fd-receipt-py' }
	);
	expect(fullState.status).toBe(200);
	expect(fullState.data.agents.map((agent) => agent.agent_id).sort()).toEqual([
		'carlos',
		'joao',
		'maria'
	]);
	const fullCheckpoint = await apiPost<{
		state_digest: string;
		snapshot: { agents: unknown[]; model_profiles: unknown[] };
	}>(page.request, 'python', 'runs/fd-receipt-py/checkpoints/query', {
		version: 1,
		run_id: 'fd-receipt-py',
		tick: 10
	});
	expect(fullCheckpoint.status).toBe(200);
	expect(fullCheckpoint.data.state_digest.length).toBeGreaterThan(16);
	expect(fullCheckpoint.data.snapshot.agents).toHaveLength(3);
	expect(fullCheckpoint.data.snapshot.model_profiles.length).toBeGreaterThan(0);

	await page.goto('/lab');
	await expect(page.locator('.lab-root')).toBeVisible();
	await expect(page.locator('.sidebar')).toContainText('Forgotten Debt');
	await expect(page.locator('.auth-chip')).toContainText('Ava Evaluator');

	// Logout clears the session and lands on the signed-out page.
	await page.locator('.auth-chip button[type="submit"]').click();
	await expect(page).toHaveURL(new RegExp(`^${BASE_URL}/auth/signed-out$`));
	await expect(page.locator('h1')).toHaveText('Sessão encerrada');
	expect((await page.request.get('/auth/session')).status()).toBe(401);
	const unauthorizedState = await apiPost(page.request, 'python', 'runs/fd-receipt-py/state', {
		version: 1,
		run_id: 'fd-receipt-py'
	});
	expect(unauthorizedState.status).toBe(401);

	// Participant signs in; the Lab is replaced by a restricted Jandaia view.
	await signIn(page, 'participant');
	await expect(page).toHaveURL(new RegExp(`^${BASE_URL}/$`));
	await expect(page.locator('.auth-chip')).toContainText('Carla Participant');
	await expect(page.locator('.auth-chip')).toContainText('participante · Carlos');
	await expect(page.locator('.switch a')).toHaveCount(1);
	await expect(page.locator('.hotspot')).toHaveCount(1);
	await expect(page.locator('.hotspot')).toHaveAttribute('aria-label', /Carlos/);
	await expect(page.locator('.inspector .name')).toHaveText('Carlos');

	const participantSession = await page.request.get('/auth/session');
	expect(participantSession.status()).toBe(200);
	const participantBody = (await participantSession.json()) as {
		user: { email: string };
		membership: { role: string; agentId: string; runs: string[] };
	};
	expect(participantBody.user.email).toBe('participant@anga.test');
	expect(participantBody.membership.role).toBe('participant');
	expect(participantBody.membership.agentId).toBe('carlos');
	expect(participantBody.membership.runs).toEqual(RUNS);

	await page.goto('/lab');
	await expect(page).toHaveURL(new RegExp(`^${BASE_URL}/\\?auth_denied=lab$`));
	await expect(page.locator('.inspector .name')).toHaveText('Carlos');

	const filteredState = await apiPost<{
		agents: Array<{ agent_id: string }>;
	}>(page.request, 'python', 'runs/fd-receipt-py/state', {
		version: 1,
		run_id: 'fd-receipt-py'
	});
	expect(filteredState.status).toBe(200);
	expect(filteredState.data.agents.map((agent) => agent.agent_id)).toEqual(['carlos']);

	const filteredCheckpoint = await apiPost<{
		state_digest: string | null;
		snapshot: {
			agents: Array<{ agent_id: string }>;
			memories: Array<{ agent_id: string }>;
			beliefs: Array<{ agent_id: string }>;
			relationships: Array<{ agent_id: string }>;
			model_profiles: unknown[];
			events: Array<{ kind: string; payload: Record<string, unknown> }>;
		};
	}>(page.request, 'python', 'runs/fd-receipt-py/checkpoints/query', {
		version: 1,
		run_id: 'fd-receipt-py',
		tick: 10
	});
	expect(filteredCheckpoint.status).toBe(200);
	expect(filteredCheckpoint.data.state_digest).toBeNull();
	const snapshot = filteredCheckpoint.data.snapshot;
	expect(snapshot.agents.map((row) => row.agent_id)).toEqual(['carlos']);
	expect(snapshot.memories.length).toBeGreaterThan(0);
	expect(snapshot.memories.every((row) => row.agent_id === 'carlos')).toBe(true);
	expect(snapshot.beliefs.every((row) => row.agent_id === 'carlos')).toBe(true);
	expect(snapshot.relationships.every((row) => row.agent_id === 'carlos')).toBe(true);
	expect(snapshot.model_profiles).toEqual([]);
	expect(JSON.stringify(snapshot)).not.toContain('local-policy-v1');
	expect(JSON.stringify(snapshot)).not.toContain('request_digest');
	for (const event of snapshot.events) {
		if (event.kind === 'dialogue') {
			expect([event.payload.speaker, event.payload.to]).toContain('carlos');
			expect(event.payload.provider).toBeUndefined();
			expect(event.payload.usage).toBeUndefined();
		} else if (Array.isArray(event.payload.visible_to)) {
			expect(event.payload.visible_to).toContain('carlos');
		}
	}

	const allowedRust = await apiPost(page.request, 'rust', 'runs/fd-rumor-rs/state', {
		version: 1,
		run_id: 'fd-rumor-rs'
	});
	expect(allowedRust.status).toBe(200);
	expect(JSON.stringify(allowedRust.data)).toContain('"agent_id":"carlos"');
	expect(JSON.stringify(allowedRust.data)).not.toContain('"agent_id":"joao"');

	// Commands, fork and unassigned runs are forbidden; mismatched run_id is rejected.
	for (const [path, body] of [
		['runs', { version: 1, run_id: 'live-part-py', scenario: 'forgotten-debt', branch: 'receipt' }],
		['runs/fd-receipt-py/advance', { version: 1, run_id: 'fd-receipt-py', until_tick: 10 }],
		[
			'runs/fd-receipt-py/fork',
			{ version: 1, run_id: 'fd-receipt-py', fork_run_id: 'fork-x', tick: 5 }
		],
		[
			'runs/fd-receipt-py/agents/carlos/model-profile',
			{
				version: 1,
				run_id: 'fd-receipt-py',
				agent_id: 'carlos',
				provider: 'local-policy-v1',
				model: 'local-policy-v1',
				mode: 'live',
				cassette_id: null
			}
		],
		['runs/fd-receipt-py/models/usage', { version: 1, run_id: 'fd-receipt-py' }]
	] as const) {
		const response = await apiPost(page.request, 'python', path, body as Record<string, unknown>);
		expect(response.status, path).toBe(403);
	}
	const forbiddenRun = await apiPost(page.request, 'python', 'runs/live-other-py/state', {
		version: 1,
		run_id: 'live-other-py'
	});
	expect(forbiddenRun.status).toBe(403);
	const mismatchedBody = await apiPost(page.request, 'python', 'runs/fd-receipt-py/state', {
		version: 1,
		run_id: 'fd-rumor-py'
	});
	expect(mismatchedBody.status).toBe(409);

	const stream = await apiPost<{
		next_seq: number;
		entries: Array<{ kind: string; payload: Record<string, unknown> }>;
	}>(page.request, 'python', 'runs/fd-receipt-py/stream', {
		version: 1,
		run_id: 'fd-receipt-py',
		after_seq: 0,
		limit: 100
	});
	expect(stream.status).toBe(200);
	expect(stream.data.next_seq).toBeGreaterThan(0);
	expect(
		stream.data.entries.every((entry) => entry.kind === 'event' || entry.kind === 'dialogue')
	).toBe(true);
	expect(JSON.stringify(stream.data)).not.toContain('state_digest');
	expect(JSON.stringify(stream.data)).not.toContain('retired');
	expect(JSON.stringify(stream.data)).not.toContain('request_digest');
	for (const entry of stream.data.entries) {
		if (entry.kind === 'dialogue') {
			expect([entry.payload.speaker, entry.payload.to]).toContain('carlos');
		}
	}

	// WebSocket upgrades require membership and filter participant frames.
	const wsAllowed = await page.evaluate(async () => {
		return await new Promise<{ opened: boolean; frames: Array<Record<string, unknown>> }>(
			(resolve) => {
				const frames: Array<Record<string, unknown>> = [];
				const socket = new WebSocket(
					`ws://${location.host}/api/ws/python/runs/fd-receipt-py/stream/ws?after_seq=0`
				);
				let opened = false;
				const timer = setTimeout(() => {
					socket.close();
					resolve({ opened, frames });
				}, 4000);
				socket.onopen = () => {
					opened = true;
				};
				socket.onmessage = (event) => {
					if (typeof event.data !== 'string' || event.data === 'pong') return;
					try {
						frames.push(JSON.parse(event.data) as Record<string, unknown>);
					} catch {
						return;
					}
					if (frames.some((frame) => frame.type === 'entries')) {
						clearTimeout(timer);
						socket.close();
						resolve({ opened, frames });
					}
				};
				socket.onerror = () => {
					clearTimeout(timer);
					resolve({ opened, frames });
				};
			}
		);
	});
	expect(wsAllowed.opened).toBe(true);
	expect(wsAllowed.frames.some((frame) => frame.type === 'ready')).toBe(true);
	const entryFrames = wsAllowed.frames.filter((frame) => frame.type === 'entries');
	expect(entryFrames.length).toBeGreaterThan(0);
	for (const frame of entryFrames) {
		expect(typeof frame.next_seq).toBe('number');
		const entries = (frame.entries ?? []) as Array<{
			kind: string;
			payload: Record<string, unknown>;
		}>;
		for (const entry of entries) {
			expect(['event', 'dialogue']).toContain(entry.kind);
			if (entry.kind === 'dialogue') {
				expect([entry.payload.speaker, entry.payload.to]).toContain('carlos');
				expect(entry.payload.provider).toBeUndefined();
			}
		}
	}
	expect(JSON.stringify(wsAllowed.frames)).not.toContain('state_digest');
	expect(JSON.stringify(wsAllowed.frames)).not.toContain('retired');

	const wsForbidden = await page.evaluate(async () => {
		return await new Promise<boolean>((resolve) => {
			const socket = new WebSocket(
				`ws://${location.host}/api/ws/python/runs/live-other-py/stream/ws?after_seq=0`
			);
			let opened = false;
			const timer = setTimeout(() => {
				socket.close();
				resolve(opened);
			}, 2500);
			socket.onopen = () => {
				opened = true;
			};
			socket.onerror = () => {
				clearTimeout(timer);
				resolve(opened);
			};
			socket.onclose = () => {
				clearTimeout(timer);
				resolve(opened);
			};
		});
	});
	expect(wsForbidden).toBe(false);

	expect(errors).toEqual([]);
});

test('OIDC rejects an id_token with the wrong nonce', async ({ page, context }) => {
	test.setTimeout(60_000);
	await context.addCookies([{ name: 'fake_idp_bad_nonce', value: '1', url: IDP_ORIGIN }]);
	await signIn(page, 'evaluator');
	await expect(page).toHaveURL(
		new RegExp(`^${BASE_URL}/auth/denied\\?reason=verification_failed$`)
	);
	await expect(page.locator('h1')).toHaveText('Acesso não autorizado');
	await expect(page.locator('.auth-body')).toContainText(
		'Não foi possível validar a identidade retornada pelo provedor.'
	);
	const session = await page.request.get('/auth/session');
	expect(session.status()).toBe(401);
});
