import {
	test,
	expect,
	request as playwrightRequest,
	type Page,
	type APIRequestContext
} from '@playwright/test';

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
	await expect(page.locator('.switch a')).toHaveCount(3);

	const evaluatorSession = await page.request.get('/auth/session');
	expect(evaluatorSession.status()).toBe(200);
	const evaluatorBody = (await evaluatorSession.json()) as {
		mode: string;
		authenticated: boolean;
		user: { email: string; mfa: boolean };
		membership: { role: string; runs: string[] | null };
	};
	expect(evaluatorBody.mode).toBe('oidc');
	expect(evaluatorBody.authenticated).toBe(true);
	expect(evaluatorBody.user.email).toBe('evaluator@anga.test');
	expect(evaluatorBody.user.mfa).toBe(false);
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
	await expect(page.getByTestId('model-panel')).toBeVisible();

	// Member administration requires step-up MFA, then edits the membership store.
	const adminBlocked = await page.request.get('/api/admin/members');
	expect(adminBlocked.status()).toBe(403);
	expect(((await adminBlocked.json()) as { error: string }).error).toBe('mfa_required');
	await page.goto('/admin/members');
	await expect(page.locator('.mfa-gate')).toContainText('Verificação em dois fatores necessária');
	await page.locator('.mfa-gate a.primary').click();
	await expect(page).toHaveURL(new RegExp(`^${IDP_ORIGIN}/oauth/authorize`));
	await expect(page).toHaveURL(/acr_values=mfa/);
	await page.locator('[data-role="evaluator"]').click();
	await expect(page).toHaveURL(new RegExp(`^${BASE_URL}/admin/members$`));
	await expect(page.locator('.mfa-gate')).toHaveCount(0);
	const elevatedSession = (await (await page.request.get('/auth/session')).json()) as {
		user: { mfa: boolean };
	};
	expect(elevatedSession.user.mfa).toBe(true);
	await page.locator('#member-sub').fill('sub-admin-test');
	await page.locator('#member-role').selectOption('participant');
	await page.locator('#member-agent').fill('maria');
	await page.locator('#member-runs').fill('fd-receipt-py, fd-rumor-rs');
	await page.getByRole('button', { name: 'Salvar membro' }).click();
	await expect(page.locator('.member-row').filter({ hasText: 'sub-admin-test' })).toContainText(
		'maria'
	);
	const adminList = (await (await page.request.get('/api/admin/members')).json()) as {
		members: Array<{ sub: string; role: string; agentId: string | null; runs: string[] | null }>;
	};
	expect(adminList.members.find((member) => member.sub === 'sub-admin-test')).toEqual({
		sub: 'sub-admin-test',
		role: 'participant',
		agentId: 'maria',
		runs: ['fd-receipt-py', 'fd-rumor-rs']
	});
	await expect(
		page
			.locator('.member-row')
			.filter({ hasText: 'sub-evaluator' })
			.getByRole('button', { name: 'Remover' })
	).toBeDisabled();
	page.once('dialog', (dialog) => void dialog.accept());
	await page
		.locator('.member-row')
		.filter({ hasText: 'sub-admin-test' })
		.getByRole('button', { name: 'Remover' })
		.click();
	await expect(page.locator('.member-row').filter({ hasText: 'sub-admin-test' })).toHaveCount(0);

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
	const participantAdmin = await page.request.get('/api/admin/members');
	expect(participantAdmin.status()).toBe(403);
	await page.goto('/admin/members');
	await expect(page).toHaveURL(new RegExp(`^${BASE_URL}/\\?auth_denied=admin$`));

	await page.goto('/lab');
	await expect(page).toHaveURL(new RegExp(`^${BASE_URL}/\\?auth_denied=lab$`));
	await expect(page.locator('.inspector .name')).toHaveText('Carlos');

	// Paired sessions are evaluator tools: the view redirects and the BFF denies
	// pair steps, ownership and timing reads for participants.
	await page.goto('/lab/paired');
	await expect(page).toHaveURL(new RegExp(`^${BASE_URL}/\\?auth_denied=lab$`));
	for (const path of ['advance', 'ownership', 'timings']) {
		const denied = await apiPost(page.request, 'python', `runs/fd-receipt-py/${path}`, {
			version: 1,
			run_id: 'fd-receipt-py',
			...(path === 'advance' ? { until_tick: 10, request_id: 'p', expected_tick: 10 } : {})
		});
		expect(denied.status).toBe(403);
	}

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
		['runs/fd-receipt-py/models/usage', { version: 1, run_id: 'fd-receipt-py' }],
		['runs/fd-receipt-py/models/accounting', { version: 1, run_id: 'fd-receipt-py' }],
		['runs/fd-receipt-py/models/budget', { version: 1, run_id: 'fd-receipt-py', call_limit: 1 }]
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

test('OIDC refresh token rotation rejects reuse', async ({ page }) => {
	test.setTimeout(60_000);
	await signIn(page, 'evaluator');
	await expect(page).toHaveURL(new RegExp(`^${BASE_URL}/$`));
	const before = (await page.context().cookies()).find((cookie) => cookie.name === 'anga_refresh');
	expect(before?.value).toBeTruthy();
	const refreshResponse = await page.request.post('/auth/refresh', {
		headers: { 'content-type': 'application/json' },
		data: {}
	});
	expect(refreshResponse.status()).toBe(200);
	const refreshBody = (await refreshResponse.json()) as {
		mode: string;
		authenticated: boolean;
		user: { email: string; mfa: boolean };
		membership: { role: string };
	};
	expect(refreshBody.mode).toBe('oidc');
	expect(refreshBody.authenticated).toBe(true);
	expect(refreshBody.user.email).toBe('evaluator@anga.test');
	expect(refreshBody.user.mfa).toBe(false);
	expect(refreshBody.membership.role).toBe('evaluator');
	const after = (await page.context().cookies()).find((cookie) => cookie.name === 'anga_refresh');
	expect(after?.value).toBeTruthy();
	expect(after?.value).not.toBe(before?.value);

	// Expiring the short session cookie slides it from the refresh cookie.
	await page.context().clearCookies({ name: 'anga_session' });
	await page.goto('/');
	await expect(page).toHaveURL(new RegExp(`^${BASE_URL}/$`));
	await expect(page.locator('.inspector .name')).toContainText('Carlos');
	expect(
		(await page.context().cookies()).find((cookie) => cookie.name === 'anga_session')?.value
	).toBeTruthy();

	// Two requests one after the other with the same expired session, as when a
	// page poll and a navigation overlap: the late one must not end the session.
	const current = (await page.context().cookies()).find((c) => c.name === 'anga_refresh');
	const late = await playwrightRequest.newContext({
		baseURL: BASE_URL,
		extraHTTPHeaders: { cookie: `anga_refresh=${encodeURIComponent(current?.value ?? '')}` }
	});
	for (let attempt = 0; attempt < 2; attempt += 1) {
		expect((await late.get('/', { maxRedirects: 0 })).status()).toBe(200);
	}
	await late.dispose();

	const raw = await playwrightRequest.newContext({
		baseURL: BASE_URL,
		extraHTTPHeaders: {
			cookie: `anga_refresh=${encodeURIComponent(before?.value ?? '')}`,
			'content-type': 'application/json'
		}
	});
	// The server keeps a finished exchange for 10 s; after that the issuer decides.
	let reuse = await raw.post('/auth/refresh', { data: {} });
	await expect(async () => {
		reuse = await raw.post('/auth/refresh', { data: {} });
		expect(reuse.status()).toBe(401);
	}).toPass({ intervals: [1_000], timeout: 20_000 });
	expect(((await reuse.json()) as { error: string }).error).toBe('refresh_failed');
	await raw.dispose();
	expect((await page.request.get('/auth/session')).status()).toBe(200);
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

test('participant commands: own agent only, message and transfer', async ({ page }) => {
	test.setTimeout(90_000);
	const commandRun = 'live-part-cmd-py';

	// Evaluator elevates with MFA, opens a live run and grants it to the participant.
	await signIn(page, 'evaluator');
	await page.goto('/auth/step-up?returnTo=%2Fadmin%2Fmembers');
	await expect(page).toHaveURL(new RegExp(`^${IDP_ORIGIN}/oauth/authorize`));
	await expect(page).toHaveURL(/acr_values=mfa/);
	await page.locator('[data-role="evaluator"]').click();
	await expect(page).toHaveURL(new RegExp(`^${BASE_URL}/admin/members$`));
	const created = await page.request.post('/api/engine/python/runs', {
		headers: { 'content-type': 'application/json' },
		data: {
			version: 1,
			run_id: commandRun,
			scenario: 'forgotten-debt',
			branch: 'receipt'
		}
	});
	expect(created.status()).toBe(200);
	const advanced = await page.request.post(`/api/engine/python/runs/${commandRun}/advance`, {
		headers: { 'content-type': 'application/json' },
		data: { version: 1, run_id: commandRun, until_tick: 1 }
	});
	expect(advanced.status()).toBe(200);
	const updated = await page.request.put('/api/admin/members/sub-participant', {
		headers: { 'content-type': 'application/json' },
		data: { role: 'participant', agentId: 'carlos', runs: [...RUNS, commandRun] }
	});
	expect(updated.status()).toBe(200);
	await page.locator('.auth-chip button[type="submit"]').click();
	await expect(page).toHaveURL(new RegExp(`^${BASE_URL}/auth/signed-out$`));

	await signIn(page, 'participant');
	await page.goto(`/?engine=python&run=${commandRun}&tick=1&resident=carlos`);
	await expect(page.locator('.inspector .name')).toHaveText('Carlos');
	await expect(page.locator('.composer')).toBeVisible();
	await expect(page.locator('a.cta')).toHaveCount(0);

	await page.locator('#participant-text').fill('Hello from the participant.');
	await page.locator('.composer .send').click();
	await expect(page.locator('.composer .feedback.ok')).toContainText('Mensagem enviada no tick 1.');
	await expect(page.locator('.inspector .quote p')).toContainText('Hello from the participant.');

	const spoof = await apiPost(page.request, 'python', `runs/${commandRun}/commands`, {
		version: 1,
		run_id: commandRun,
		command_id: 'cmd-spoof-1',
		agent_id: 'joao',
		kind: 'say',
		to: 'carlos',
		text: 'Spoofed message'
	});
	expect(spoof.status).toBe(403);
	expect((spoof.data as { error?: string }).error).toBe('agent_forbidden');

	await page.locator('.composer .kind-switch button').filter({ hasText: 'Transferência' }).click();
	await page.locator('#participant-amount').fill('250');
	await page.locator('.composer .send').click();
	await expect(page.locator('.composer .feedback.ok')).toContainText(
		'Transferência aceita no tick 1.'
	);
	const state = await apiPost<{ agents: Array<{ agent_id: string; balance: number }> }>(
		page.request,
		'python',
		`runs/${commandRun}/state`,
		{ version: 1, run_id: commandRun }
	);
	expect(state.status).toBe(200);
	expect(
		state.data.agents.map((agent) => ({ id: agent.agent_id, balance: agent.balance }))
	).toEqual([{ id: 'carlos', balance: 7750 }]);

	await page.locator('#participant-amount').fill('999999999');
	await page.locator('.composer .send').click();
	await expect(page.locator('.composer .feedback.error')).toContainText('Transferência recusada');

	// Participant slot claim: server owns the controller identity and rejects spoofing.
	await expect(page.locator('.slot')).toContainText('Nenhum posto assumido');
	await page.locator('.slot .claim').click();
	await expect(page.locator('.slot .state')).toContainText('Posto de carlos assumido no tick 1.');
	const claimRetry = await apiPost<{ controller: string; status: string }>(
		page.request,
		'python',
		`runs/${commandRun}/slots/claim`,
		{
			version: 1,
			run_id: commandRun,
			agent_id: 'carlos',
			controller: 'spoofed-controller'
		}
	);
	expect(claimRetry.status).toBe(200);
	expect(claimRetry.data.status).toBe('claimed');
	expect(claimRetry.data.controller).toBe('sub-participant');
	const forgedAgent = await apiPost(page.request, 'python', `runs/${commandRun}/slots/claim`, {
		version: 1,
		run_id: commandRun,
		agent_id: 'joao',
		controller: 'sub-participant'
	});
	expect(forgedAgent.status).toBe(403);
	expect((forgedAgent.data as { error?: string }).error).toBe('agent_forbidden');

	// Commands through a claimed slot still work: the BFF injects the session sub as controller.
	await page.locator('.composer .kind-switch button').filter({ hasText: 'Mensagem' }).click();
	await page.locator('#participant-text').fill('Command through the claimed slot.');
	await page.locator('.composer .send').click();
	await expect(page.locator('.composer .feedback.ok')).toContainText('Mensagem enviada no tick 1.');
	const slotCommand = await apiPost(page.request, 'python', `runs/${commandRun}/commands`, {
		version: 1,
		run_id: commandRun,
		command_id: 'cmd-slot-controller',
		agent_id: 'carlos',
		kind: 'say',
		to: 'joao',
		text: 'BFF owns the slot controller.',
		controller: 'spoofed-controller'
	});
	expect(slotCommand.status).toBe(200);
	expect((slotCommand.data as { accepted?: boolean }).accepted).toBe(true);

	// Hand back control: releases the engine slot and revokes the run grant immediately.
	let handBackBody: { released: boolean; slot_released: boolean; runs: string[] } | null = null;
	await page.route('**/api/participant/hand-back', async (route) => {
		const response = await route.fetch();
		handBackBody = (await response.json()) as {
			released: boolean;
			slot_released: boolean;
			runs: string[];
		};
		await route.fulfill({ response, json: handBackBody });
	});
	await page.locator('.slot .handback').click();
	await expect(page).toHaveURL(new RegExp(`^${BASE_URL}/$`));
	expect(handBackBody).not.toBeNull();
	expect(handBackBody!.released).toBe(true);
	expect(handBackBody!.slot_released).toBe(true);
	expect(handBackBody!.runs).not.toContain(commandRun);
	await page.unroute('**/api/participant/hand-back');
	const afterHandBack = await apiPost(page.request, 'python', `runs/${commandRun}/state`, {
		version: 1,
		run_id: commandRun
	});
	expect(afterHandBack.status).toBe(403);
	const afterHandBackCommand = await apiPost(
		page.request,
		'python',
		`runs/${commandRun}/commands`,
		{
			version: 1,
			run_id: commandRun,
			command_id: 'cmd-after-handback',
			agent_id: 'carlos',
			kind: 'say',
			to: 'joao',
			text: 'should be rejected'
		}
	);
	expect(afterHandBackCommand.status).toBe(403);
});
