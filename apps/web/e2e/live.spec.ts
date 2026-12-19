import { test, expect } from '@playwright/test';

test('live run autoplay, lagging recovery, reconnect and workspace state', async ({ page }) => {
	const errors: string[] = [];
	let allowMissingRuns = true;
	page.on('pageerror', (error) => errors.push(`pageerror: ${error.message}`));
	page.on('console', (message) => {
		if (message.type() === 'error' && !message.text().startsWith('Failed to load resource:')) {
			const location = message.location();
			errors.push(`console: ${message.text()} @ ${location.url || 'unknown'}`);
		}
	});
	page.on('response', (response) => {
		if (response.status() < 400) return;
		const expectedMissing =
			allowMissingRuns &&
			response.status() === 404 &&
			/\/api\/engine\/(python|rust)\/runs\/[^/]+\/state$/.test(response.url());
		if (!expectedMissing) errors.push(`http ${response.status()} ${response.url()}`);
	});

	await page.addInitScript(() => {
		const Native = window.WebSocket;
		const sockets: WebSocket[] = [];
		function TrackingWebSocket(url: string | URL, protocols?: string | string[]) {
			const socket = new Native(url, protocols);
			sockets.push(socket);
			return socket;
		}
		const win = window as unknown as {
			WebSocket: typeof WebSocket;
			__closeAllSockets?: () => void;
		};
		win.WebSocket = TrackingWebSocket as unknown as typeof WebSocket;
		win.__closeAllSockets = () => {
			for (const socket of sockets) {
				try {
					socket.close();
				} catch {
					// already closed
				}
			}
		};
	});

	const quote = page.locator('.dialogue-card blockquote');
	const prepare = page.locator('.state-panel .primary-btn');
	const playToggle = page.locator('.advance-btn.play-toggle');
	const eventToggle = page.locator('.advance-btn.event-toggle');
	const advanceTick = page.locator('.advance-btn').filter({ hasText: 'Avançar tick' });
	const advanceEnd = page.locator('.advance-btn').filter({ hasText: 'Até o fim' });
	const digestLabel = page.locator('.digest-box .side-label');
	const legendCount = page.locator('.timeline-panel .panel-legend .muted');
	const engineTicks = page.locator('.engine-cell .engine-tick');

	await page.goto('/lab');
	await expect(prepare.or(quote)).toBeVisible();
	if (await prepare.isVisible()) {
		await prepare.click();
	}
	await expect(quote).toBeVisible({ timeout: 30_000 });
	allowMissingRuns = false;

	// Baseline runs are complete: advancing is disabled until a live pair exists.
	await expect(playToggle).toBeDisabled();
	await expect(eventToggle).toBeDisabled();
	await expect(advanceTick).toBeDisabled();
	await expect(advanceEnd).toBeDisabled();

	// Create a fresh Python/Rust live pair at tick 0 and switch to live mode.
	await page.locator('.topbar .primary-btn').click();
	await expect(page.locator('.new-run-modal')).toBeVisible();
	await page.locator('.new-run-modal .fork-actions .primary-btn').click();
	await expect(page.locator('.new-run-modal')).toHaveCount(0);
	await expect(page.locator('.ws-chip')).toHaveClass(/on/, { timeout: 20_000 });
	await expect(page.locator('.ws-chip .ws-text')).toHaveText('WebSocket conectado');
	await expect(page.locator('.run.selected .run-text em')).toHaveText(/^live-receipt-py-/);
	await expect(page.locator('.runs-list .run')).toHaveCount(6);
	await expect(digestLabel).toHaveText(/tick 0$/);
	await expect(legendCount).toContainText('1 checkpoint');
	await expect(playToggle).toBeEnabled();
	await expect(eventToggle).toBeEnabled();
	await expect(advanceEnd).toBeEnabled();
	await expect(engineTicks).toHaveCount(2);
	await expect(engineTicks.nth(0)).toHaveText('t0');
	await expect(engineTicks.nth(1)).toHaveText('t0');

	const liveRunId = (await page.locator('.run.selected .run-text em').textContent())?.trim();
	if (!liveRunId) throw new Error('missing live run id');

	// Stop-at-event autoplay at 4x pauses on tick 1 (the lend event).
	await page.locator('.speed-btn[aria-label="Velocidade 4×"]').click();
	await eventToggle.click();
	await expect(eventToggle).toHaveAttribute('aria-pressed', 'true');
	await playToggle.click();
	await expect(playToggle).toHaveAttribute('aria-pressed', 'true');
	await expect(digestLabel).toHaveText(/tick 1$/, { timeout: 30_000 });
	await expect(playToggle).toHaveAttribute('aria-pressed', 'false');
	await expect(legendCount).toContainText('2 checkpoints');
	await expect(page.locator('.feed')).toContainText('evento');
	await expect(page.locator('.feed')).toContainText('carlos → joao');

	// Disabling stop-at-event lets autoplay reach tick 10 and stop at completion.
	await eventToggle.click();
	await expect(eventToggle).toHaveAttribute('aria-pressed', 'false');
	await playToggle.click();
	await expect(digestLabel).toHaveText(/tick 10$/, { timeout: 45_000 });
	await expect(quote).toContainText('joao has repaid me');
	await expect(page.locator('.head-side .ok-chip')).toContainText('0 divergências');
	await expect(page.locator('.ws-chip .ws-text')).toHaveText('WebSocket conectado');
	await expect(playToggle).toHaveAttribute('aria-pressed', 'false');
	await expect(playToggle).toBeDisabled();
	await expect(legendCount).toContainText('11 checkpoints');
	await expect(page.locator('.feed')).toContainText('diálogo');

	// Jandaia loads the live run, keeps live mode and returns to the same pair.
	await page.locator('.jump-btn').click();
	await expect(page.locator('.inspector .name')).toHaveText('Carlos');
	await expect(page.locator('.inspector .quote p')).toContainText('joao has repaid me');
	await expect(page.locator('.status')).toContainText('ao vivo');
	await expect(page.locator('.status i')).toHaveClass(/on/);
	await page.locator('.inspector .cta').click();
	await expect(quote).toContainText('joao has repaid me', { timeout: 30_000 });
	await expect(page.locator('.run.selected .run-text em')).toHaveText(liveRunId);
	await expect(page.locator('.runs-list .run')).toHaveCount(6);
	await expect(page.locator('.head-side .ok-chip')).toContainText('0 divergências');

	// A second live pair replaces the active pair; WebSocket reconnects after drop.
	await page.locator('.topbar .primary-btn').click();
	await expect(page.locator('.new-run-modal')).toBeVisible();
	await page.locator('.new-run-modal .fork-actions .primary-btn').click();
	await expect(page.locator('.new-run-modal')).toHaveCount(0);
	await expect(page.locator('.run.selected .run-text em')).not.toHaveText(liveRunId);
	await expect(page.locator('.run.selected .run-text em')).toHaveText(/^live-receipt-py-/);
	await expect(digestLabel).toHaveText(/tick 0$/);
	await expect(legendCount).toContainText('1 checkpoint');
	await expect(page.locator('.runs-list .run')).toHaveCount(6);
	await expect(page.locator('.ws-chip .ws-text')).toHaveText('WebSocket conectado');

	await page.evaluate(() => {
		(window as unknown as { __closeAllSockets?: () => void }).__closeAllSockets?.();
	});
	await expect(page.locator('.ws-chip')).not.toHaveClass(/on/, { timeout: 5_000 });
	await expect(page.locator('.ws-chip')).toHaveClass(/on/, { timeout: 15_000 });
	await expect(page.locator('.ws-chip .ws-text')).toHaveText('WebSocket conectado');

	// Forced Rust advance failure advances only Python; UI reports Rust behind.
	const rustAdvanceRoute = '**/api/engine/rust/runs/*/advance';
	let failRustAdvance = true;
	await page.route(rustAdvanceRoute, async (route) => {
		if (failRustAdvance) {
			failRustAdvance = false;
			await route.abort();
			return;
		}
		await route.continue();
	});
	await advanceTick.click();
	await expect(page.locator('.alert')).toContainText('Falha ao avançar');
	await expect(digestLabel).toHaveText(/tick 1$/);
	await expect(engineTicks.nth(0)).toHaveText('t1');
	await expect(engineTicks.nth(1)).toHaveText('t0');
	await expect(page.locator('.head-side .ok-chip')).toContainText('Rust atrasado · tick 0');
	const syncRust = page.locator('.advance-btn').filter({ hasText: 'Avançar Rust' });
	await expect(syncRust).toBeEnabled();
	await syncRust.click();
	await expect(engineTicks.nth(1)).toHaveText('t1', { timeout: 20_000 });
	await expect(engineTicks.nth(0)).toHaveText('t1');
	await expect(page.locator('.head-side .ok-chip')).toContainText('0 divergências');
	await expect(page.locator('.digest-box .digest-status')).toContainText(
		'idêntico nos dois motores'
	);
	await expect(page.locator('.alert')).toHaveCount(0);
	await page.unroute(rustAdvanceRoute);

	// Manual pause at 1x leaves the tick unchanged.
	await page.locator('.speed-btn[aria-label="Velocidade 1×"]').click();
	await playToggle.click();
	await expect(playToggle).toHaveAttribute('aria-pressed', 'true');
	await playToggle.click();
	await expect(playToggle).toHaveAttribute('aria-pressed', 'false');
	await expect(digestLabel).toHaveText(/tick 1$/);

	expect(errors).toEqual([]);
});

test('fork pair at chosen tick and branch switch', async ({ page }) => {
	const errors: string[] = [];
	let allowMissingRuns = true;
	page.on('pageerror', (error) => errors.push(`pageerror: ${error.message}`));
	page.on('console', (message) => {
		if (message.type() === 'error' && !message.text().startsWith('Failed to load resource:')) {
			const location = message.location();
			errors.push(`console: ${message.text()} @ ${location.url || 'unknown'}`);
		}
	});
	page.on('response', (response) => {
		if (response.status() < 400) return;
		const expectedMissing =
			allowMissingRuns &&
			response.status() === 404 &&
			/\/api\/engine\/(python|rust)\/runs\/[^/]+\/state$/.test(response.url());
		if (!expectedMissing) errors.push(`http ${response.status()} ${response.url()}`);
	});

	const quote = page.locator('.dialogue-card blockquote');
	const prepare = page.locator('.state-panel .primary-btn');
	const digestValue = page.locator('.digest-box code');
	const digestLabel = page.locator('.digest-box .side-label');
	const engineTicks = page.locator('.engine-cell .engine-tick');
	const branchButtons = page.locator('.branch-switch button');

	await page.goto('/lab');
	await expect(prepare.or(quote)).toBeVisible();
	if (await prepare.isVisible()) {
		await prepare.click();
	}
	await expect(quote).toBeVisible({ timeout: 30_000 });
	allowMissingRuns = false;

	await page.goto('/lab?engine=python&run=fd-receipt-py&tick=5&resident=carlos');
	await expect(quote).toBeVisible({ timeout: 30_000 });
	await expect(page.locator('.run.selected .run-text em')).toHaveText('fd-receipt-py');
	await expect(digestLabel).toHaveText(/tick 5$/);
	await expect(branchButtons.filter({ hasText: 'receipt' })).toHaveAttribute(
		'aria-pressed',
		'true'
	);
	const parentDigest = (await digestValue.textContent())?.trim();
	if (!parentDigest) throw new Error('missing parent digest');

	// Fork dialog defaults to the selected tick and validates its range.
	await page.locator('.fork-open').click();
	await expect(page.locator('.fork-modal')).toBeVisible();
	const forkInput = page.locator('#fork-tick');
	const createFork = page.locator('.fork-actions .primary-btn');
	await expect(forkInput).toHaveValue('5');
	await forkInput.fill('99');
	await expect(createFork).toBeDisabled();
	await forkInput.fill('4');
	await expect(createFork).toBeEnabled();
	await expect(page.locator('.fork-hint')).toContainText('tick 4');
	await createFork.click();
	await expect(page.locator('.fork-modal')).toHaveCount(0);
	await expect(page.locator('.run.selected .run-text em')).toHaveText(/^fork-receipt-py-/);
	await expect(digestLabel).toHaveText(/tick 4$/);
	await expect(page.locator('.lineage-chip')).toHaveText('fork de fd-receipt-py · tick 4');
	await expect(page.locator('.runs-list .run')).toHaveCount(6);
	await expect(engineTicks.nth(0)).toHaveText('t4');
	await expect(engineTicks.nth(1)).toHaveText('t4');
	await expect(page.locator('.advance-btn.play-toggle')).toBeEnabled();

	// Advancing the fork to tick 5 matches the parent's tick-5 digest.
	const forkDigestAt4 = (await digestValue.textContent())?.trim();
	await page.locator('.advance-btn').filter({ hasText: 'Avançar tick' }).click();
	await expect(digestLabel).toHaveText(/tick 5$/, { timeout: 20_000 });
	await expect(engineTicks.nth(0)).toHaveText('t5');
	await expect(engineTicks.nth(1)).toHaveText('t5');
	await expect(page.locator('.head-side .ok-chip')).toContainText('0 divergências');
	await expect(digestValue).toHaveText(parentDigest);
	expect(forkDigestAt4).not.toBe(parentDigest);

	// Branch switcher moves between the baseline receipt and rumor pairs.
	await branchButtons.filter({ hasText: 'rumor' }).click();
	await expect(page.locator('.run.selected .run-text em')).toHaveText('fd-rumor-py');
	await expect(branchButtons.filter({ hasText: 'rumor' })).toHaveAttribute('aria-pressed', 'true');
	await expect(branchButtons.filter({ hasText: 'receipt' })).toHaveAttribute(
		'aria-pressed',
		'false'
	);
	await branchButtons.filter({ hasText: 'receipt' }).click();
	await expect(page.locator('.run.selected .run-text em')).toHaveText('fd-receipt-py');
	await expect(branchButtons.filter({ hasText: 'receipt' })).toHaveAttribute(
		'aria-pressed',
		'true'
	);

	expect(errors).toEqual([]);
});

test('non-spatial Escrow Relay scenario and branch-changing fork', async ({ page }) => {
	const errors: string[] = [];
	let allowMissingRuns = true;
	page.on('pageerror', (error) => errors.push(`pageerror: ${error.message}`));
	page.on('console', (message) => {
		if (message.type() === 'error' && !message.text().startsWith('Failed to load resource:')) {
			const location = message.location();
			errors.push(`console: ${message.text()} @ ${location.url || 'unknown'}`);
		}
	});
	page.on('response', (response) => {
		if (response.status() < 400) return;
		const expectedMissing =
			allowMissingRuns &&
			response.status() === 404 &&
			/\/api\/engine\/(python|rust)\/runs\/[^/]+\/state$/.test(response.url());
		if (!expectedMissing) errors.push(`http ${response.status()} ${response.url()}`);
	});

	const quote = page.locator('.dialogue-card blockquote');
	const prepare = page.locator('.state-panel .primary-btn');
	const digestLabel = page.locator('.digest-box .side-label');
	const engineTicks = page.locator('.engine-cell .engine-tick');

	await page.goto('/lab');
	await expect(prepare.or(quote)).toBeVisible();
	if (await prepare.isVisible()) {
		await prepare.click();
	}
	await expect(quote).toBeVisible({ timeout: 30_000 });
	allowMissingRuns = false;

	// New-run dialog chooses the non-spatial scenario.
	await page.locator('.topbar .primary-btn').click();
	const modal = page.locator('.new-run-modal');
	await expect(modal).toBeVisible();
	await expect(modal.locator('.scenario-option')).toHaveCount(3);
	await modal.locator('.scenario-option').filter({ hasText: 'Escrow Relay' }).click();
	await expect(modal.locator('.branch-option')).toHaveText(['settled', 'delayed']);
	await expect(modal.locator('.branch-option').filter({ hasText: 'settled' })).toHaveAttribute(
		'aria-pressed',
		'true'
	);
	await modal.locator('.fork-actions .primary-btn').click();
	await expect(modal).toHaveCount(0);
	await expect(page.locator('.exp-title')).toHaveText('Escrow Relay');
	await expect(page.locator('.run.selected .run-text em')).toHaveText(/^live-settled-py-/);
	const escrowRunId = (await page.locator('.run.selected .run-text em').textContent())?.trim();
	if (!escrowRunId) throw new Error('missing escrow run id');
	await expect(page.locator('.ws-chip .ws-text')).toHaveText('WebSocket conectado');
	await expect(digestLabel).toHaveText(/tick 0$/);
	await expect(page.locator('a.side-brand')).toHaveCount(0);
	await expect(page.locator('.jump-btn')).toHaveCount(0);
	await expect(page.locator('.non-spatial-note')).toBeVisible();
	await expect(page.locator('.lineage-chip.non-spatial')).toContainText('Experimento não espacial');
	await expect(page.locator('.resident-tab')).toHaveText(['Ada', 'Bruno', 'Cora']);
	await expect(page.locator('.resident-tab.active')).toContainText('Ada');
	await expect(page.locator('.resident-tab img')).toHaveCount(3);
	const branchButtons = page.locator('.branch-switch button');
	await expect(branchButtons).toHaveText(['settled', 'delayed']);
	await expect(branchButtons.filter({ hasText: 'delayed' })).toBeDisabled();
	await expect(page.locator('.tick-num')).toHaveCount(9);

	await page.locator('.advance-btn').filter({ hasText: 'Até o fim' }).click();
	await expect(digestLabel).toHaveText(/tick 8$/, { timeout: 30_000 });
	await expect(quote).toContainText('bruno has repaid me');
	await expect(page.locator('.belief-chip')).toContainText('pago');
	await expect(page.locator('.head-side .ok-chip')).toContainText('0 divergências');
	await expect(engineTicks.nth(0)).toHaveText('t8');
	await expect(engineTicks.nth(1)).toHaveText('t8');

	// Jandaia explains that a non-spatial run belongs in the Lab.
	await page.goto(`/?engine=python&run=${encodeURIComponent(escrowRunId)}&tick=8&resident=ada`);
	await expect(page.locator('.state-card h2')).toHaveText('Experimento não espacial');
	await expect(page.locator('.state-card .state-btn')).toContainText('Abrir no Angá Lab');
	await expect(page.locator('.inspector-slot')).toHaveCount(0);
	await expect(page.locator('.hotspot')).toHaveCount(0);

	// Fork from the rumor branch at tick 5 and switch the target to receipt.
	await page.goto('/lab?engine=python&run=fd-rumor-py&tick=5&resident=carlos');
	await expect(quote).toBeVisible({ timeout: 30_000 });
	await expect(page.locator('.run.selected .run-text em')).toHaveText('fd-rumor-py');
	await page.locator('.fork-open').click();
	const forkModal = page.locator('.fork-modal');
	await expect(forkModal).toBeVisible();
	await expect(forkModal.locator('.branch-option')).toHaveText(['receipt', 'rumor']);
	await expect(forkModal.locator('.branch-option').filter({ hasText: 'rumor' })).toHaveAttribute(
		'aria-pressed',
		'true'
	);
	await forkModal.locator('.branch-option').filter({ hasText: 'receipt' }).click();
	await expect(forkModal.locator('.fork-branch-hint')).toContainText(
		'Troca rumor → receipt no tick 5.'
	);
	await forkModal.locator('#fork-tick').fill('5');
	await forkModal.locator('.fork-actions .primary-btn').click();
	await expect(forkModal).toHaveCount(0);
	await expect(page.locator('.run.selected .run-text em')).toHaveText(/^fork-receipt-py-/);
	await expect(page.locator('.lineage-chip')).toHaveText('fork de fd-rumor-py · tick 5');
	await expect(digestLabel).toHaveText(/tick 5$/);
	await expect(page.locator('.head-side .ok-chip')).toContainText('0 divergências');

	await page.locator('.advance-btn').filter({ hasText: 'Até o fim' }).click();
	await expect(digestLabel).toHaveText(/tick 10$/, { timeout: 45_000 });
	await expect(quote).toContainText('joao has repaid me');
	await expect(page.locator('.belief-chip')).toContainText('pago');
	await expect(page.locator('.head-side .ok-chip')).toContainText('0 divergências');
	await expect(engineTicks.nth(0)).toHaveText('t10');
	await expect(engineTicks.nth(1)).toHaveText('t10');

	expect(errors).toEqual([]);
});

test('Harbor Works economy and administrator intervention fork keep baseline intact', async ({
	page
}) => {
	const errors: string[] = [];
	let allowMissingRuns = true;
	page.on('pageerror', (error) => errors.push(`pageerror: ${error.message}`));
	page.on('console', (message) => {
		if (message.type() === 'error' && !message.text().startsWith('Failed to load resource:')) {
			const location = message.location();
			errors.push(`console: ${message.text()} @ ${location.url || 'unknown'}`);
		}
	});
	page.on('response', (response) => {
		if (response.status() < 400) return;
		const expectedMissing =
			allowMissingRuns &&
			response.status() === 404 &&
			/\/api\/engine\/(python|rust)\/runs\/[^/]+\/state$/.test(response.url());
		if (!expectedMissing) errors.push(`http ${response.status()} ${response.url()}`);
	});

	const quote = page.locator('.dialogue-card blockquote');
	const prepare = page.locator('.state-panel .primary-btn');
	const digestLabel = page.locator('.digest-box .side-label');
	const engineTicks = page.locator('.engine-cell .engine-tick');
	const society = page.locator('.society-card');

	await page.goto('/lab');
	await expect(prepare.or(quote)).toBeVisible();
	if (await prepare.isVisible()) await prepare.click();
	await expect(quote).toBeVisible({ timeout: 30_000 });
	allowMissingRuns = false;

	// Create Harbor Works pair on the steady branch.
	await page.locator('.topbar .primary-btn').click();
	const modal = page.locator('.new-run-modal');
	await expect(modal).toBeVisible();
	await expect(modal.locator('.scenario-option')).toHaveCount(3);
	await modal.locator('.scenario-option').filter({ hasText: 'Harbor Works' }).click();
	await expect(modal.locator('.branch-option')).toHaveText(['steady', 'layoff']);
	await expect(modal.locator('.branch-option').filter({ hasText: 'steady' })).toHaveAttribute(
		'aria-pressed',
		'true'
	);
	await modal.locator('.fork-actions .primary-btn').click();
	await expect(modal).toHaveCount(0);
	await expect(page.locator('.exp-title')).toHaveText('Harbor Works');
	await expect(page.locator('.run.selected .run-text em')).toHaveText(/^live-steady-py-/);
	const steadyRunId = (await page.locator('.run.selected .run-text em').textContent())?.trim();
	if (!steadyRunId) throw new Error('missing harbor steady run id');
	await expect(page.locator('.resident-tab')).toHaveText(['Inês', 'Tomás', 'Lia']);
	await expect(society).toContainText('baker');
	await expect(society).toContainText('Padaria do Porto');
	await expect(society).toContainText('Carrinho de rua');
	await expect(society).toContainText('Nenhum posto assumido');
	await expect(digestLabel).toHaveText(/tick 0$/);

	// Advance to the end: wages and the property sale change balances and ownership.
	await page.locator('.advance-btn').filter({ hasText: 'Até o fim' }).click();
	await expect(digestLabel).toHaveText(/tick 8$/, { timeout: 45_000 });
	await expect(engineTicks.nth(0)).toHaveText('t8');
	await expect(engineTicks.nth(1)).toHaveText('t8');
	await expect(page.locator('.head-side .ok-chip')).toContainText('0 divergências');
	await expect(society).toContainText('clerk');
	await expect(society).toContainText('Carrinho de rua · dono Tomás');
	await expect(society).toContainText('Banca da praça');
	await expect(society).toContainText('inquilino Tomás');
	await expect(society).toContainText('bread · 40 unidades');
	const baselineResponse = await page.request.post(`/api/engine/python/runs/${steadyRunId}/state`, {
		data: { version: 1, run_id: steadyRunId }
	});
	expect(baselineResponse.status()).toBe(200);
	const baselineState = (await baselineResponse.json()) as {
		agents: Array<{ agent_id: string; balance: number }>;
		intervention: unknown;
	};
	expect(baselineState.intervention).toBeNull();
	const baselineBalances = baselineState.agents
		.map((agent) => [agent.agent_id, agent.balance])
		.sort();

	// Evaluator injects a hire event at tick 6 into a fork created at tick 5.
	await page.locator('.run-actions .intervene-open').click();
	const intervention = page.locator('.intervention-modal');
	await expect(intervention).toBeVisible();
	await expect(intervention).toHaveAttribute('aria-modal', 'true');
	await intervention.locator('#intervention-fork-tick').fill('5');
	await intervention.locator('#intervention-event-tick').fill('6');
	await intervention.locator('#intervention-actor').fill('admin-ui');
	await intervention.locator('#intervention-origin').fill('e2e-test');
	await intervention.locator('#intervention-event-id').fill('bonus_hire');
	await intervention.locator('#intervention-kind').selectOption('hire');
	await intervention.locator('#iv-from').fill('ines');
	await intervention.locator('#iv-to').fill('tomas');
	await intervention.locator('#iv-job').fill('night_shift');
	await intervention.locator('#iv-wage').fill('100');
	await intervention.locator('#iv-period').fill('1');
	await intervention
		.locator('.fork-actions .ghost-btn')
		.filter({ hasText: 'Adicionar evento' })
		.click();
	await expect(intervention.locator('.pending-row')).toHaveCount(1);
	await expect(intervention.locator('.pending-row')).toContainText('bonus_hire');
	await intervention.locator('#intervention-event-tick').fill('7');
	await intervention.locator('#intervention-event-id').fill('bread_price');
	await intervention.locator('#intervention-kind').selectOption('price');
	await intervention.locator('#iv-good').fill('bread');
	await intervention.locator('#iv-price').fill('55');
	await intervention.locator('.fork-actions .primary-btn').click();
	await expect(intervention).toHaveCount(0);
	await expect(page.locator('.run.selected .run-text em')).toHaveText(/^fork-steady-py-/);
	await expect(page.locator('.lineage-chip:not(.non-spatial)')).toContainText(
		`fork de ${steadyRunId} · tick 5`
	);
	await expect(society).toContainText('Intervenção');
	await expect(society).toContainText('admin-ui');
	await expect(society).toContainText('e2e-test');
	await expect(society).toContainText('2 evento(s)');
	await expect(society).toContainText('ticks 6, 7');
	await expect(digestLabel).toHaveText(/tick 5$/);
	const interventionRunId = (await page.locator('.run.selected .run-text em').textContent())
		?.trim()
		?.replace(/ · intervenção$/, '');
	if (!interventionRunId) throw new Error('missing intervention run id');

	await page.locator('.advance-btn').filter({ hasText: 'Até o fim' }).click();
	await expect(digestLabel).toHaveText(/tick 8$/, { timeout: 45_000 });
	await expect(page.locator('.head-side .ok-chip')).toContainText('0 divergências');
	await expect(society).toContainText('night_shift');
	await expect(society).toContainText('100 a cada 1 tick(s)');
	await expect(society).toContainText('bread · 55 unidades');
	await expect(page.locator('.run.selected .run-text em')).toContainText('intervenção');

	const interventionResponse = await page.request.post(
		`/api/engine/python/runs/${interventionRunId}/state`,
		{ data: { version: 1, run_id: interventionRunId } }
	);
	expect(interventionResponse.status()).toBe(200);
	const interventionState = (await interventionResponse.json()) as {
		agents: Array<{ agent_id: string; balance: number }>;
		intervention: {
			id: string;
			actor: string;
			origin: string;
			events: Array<{ id: string; tick: number }>;
		};
	};
	expect(interventionState.intervention.actor).toBe('admin-ui');
	expect(interventionState.intervention.origin).toBe('e2e-test');
	expect(interventionState.intervention.events.map((event) => event.id)).toEqual([
		'bonus_hire',
		'bread_price'
	]);
	expect(
		interventionState.agents.map((agent) => [agent.agent_id, agent.balance]).sort()
	).not.toEqual(baselineBalances);

	const baselineAfter = await page.request.post(`/api/engine/python/runs/${steadyRunId}/state`, {
		data: { version: 1, run_id: steadyRunId }
	});
	expect(baselineAfter.status()).toBe(200);
	const baselineAfterState = (await baselineAfter.json()) as {
		agents: Array<{ agent_id: string; balance: number }>;
		intervention: unknown;
		current_tick: number;
	};
	expect(baselineAfterState.current_tick).toBe(8);
	expect(baselineAfterState.intervention).toBeNull();
	expect(baselineAfterState.agents.map((agent) => [agent.agent_id, agent.balance]).sort()).toEqual(
		baselineBalances
	);

	expect(errors).toEqual([]);
});
