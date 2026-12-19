import { test, expect } from '@playwright/test';

test('live run autoplay, advance controls and workspace state', async ({ page }) => {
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
	const playToggle = page.locator('.advance-btn.play-toggle');
	const advanceTick = page.locator('.advance-btn').filter({ hasText: 'Avançar tick' });
	const advanceEnd = page.locator('.advance-btn').filter({ hasText: 'Até o fim' });
	const digestLabel = page.locator('.digest-box .side-label');
	const legendCount = page.locator('.timeline-panel .panel-legend .muted');

	await page.goto('/lab');
	await expect(prepare.or(quote)).toBeVisible();
	if (await prepare.isVisible()) {
		await prepare.click();
	}
	await expect(quote).toBeVisible({ timeout: 30_000 });
	allowMissingRuns = false;

	// Baseline runs are complete: advancing is disabled until a live pair exists.
	await expect(playToggle).toBeDisabled();
	await expect(advanceTick).toBeDisabled();
	await expect(advanceEnd).toBeDisabled();

	// Create a fresh Python/Rust live pair at tick 0 and switch to live mode.
	await page.locator('.topbar .primary-btn').click();
	await expect(page.locator('.ws-chip')).toHaveClass(/on/, { timeout: 20_000 });
	await expect(page.locator('.ws-chip .ws-text')).toHaveText('WebSocket conectado');
	await expect(page.locator('.run.selected .run-text em')).toHaveText(/^live-receipt-py-/);
	await expect(page.locator('.runs-list .run')).toHaveCount(6);
	await expect(digestLabel).toContainText('tick 0');
	await expect(legendCount).toContainText('1 checkpoint');
	await expect(playToggle).toBeEnabled();
	await expect(advanceTick).toBeEnabled();
	await expect(advanceEnd).toBeEnabled();

	const liveRunId = (await page.locator('.run.selected .run-text em').textContent())?.trim();
	if (!liveRunId) throw new Error('missing live run id');

	// Autoplay at 4x advances both engines to tick 10 and stops at the end.
	await page.locator('.speed-btn[aria-label="Velocidade 4×"]').click();
	await expect(page.locator('.speed-btn[aria-label="Velocidade 4×"]')).toHaveAttribute(
		'aria-pressed',
		'true'
	);
	await playToggle.click();
	await expect(playToggle).toHaveAttribute('aria-pressed', 'true');
	await expect(digestLabel).toContainText('tick 10', { timeout: 45_000 });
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

	// A second live pair replaces the active pair, then manual advance and pause work.
	await page.locator('.topbar .primary-btn').click();
	await expect(page.locator('.run.selected .run-text em')).not.toHaveText(liveRunId);
	await expect(page.locator('.run.selected .run-text em')).toHaveText(/^live-receipt-py-/);
	await expect(digestLabel).toContainText('tick 0');
	await expect(legendCount).toContainText('1 checkpoint');
	await expect(page.locator('.runs-list .run')).toHaveCount(6);
	await expect(page.locator('.ws-chip .ws-text')).toHaveText('WebSocket conectado');

	await advanceTick.click();
	await expect(digestLabel).toContainText('tick 1');
	await expect(legendCount).toContainText('2 checkpoints');
	await expect(page.locator('.advance-btn').filter({ hasText: 'Avançar tick' })).toBeEnabled();

	await page.locator('.speed-btn[aria-label="Velocidade 1×"]').click();
	await playToggle.click();
	await expect(playToggle).toHaveAttribute('aria-pressed', 'true');
	await playToggle.click();
	await expect(playToggle).toHaveAttribute('aria-pressed', 'false');
	await expect(digestLabel).toContainText('tick 1');

	expect(errors).toEqual([]);
});
