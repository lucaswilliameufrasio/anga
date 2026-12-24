import { expect, test } from '@playwright/test';

test('Tide House family panel, inheritance and disabled control', async ({ page }) => {
	const errors: string[] = [];
	let allowMissingRuns = true;
	page.on('pageerror', (error) => errors.push(`pageerror: ${error.message}`));
	page.on('console', (message) => {
		if (message.type() === 'error' && !message.text().startsWith('Failed to load resource:')) {
			errors.push(`console: ${message.text()}`);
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
	const panel = page.locator('.subsystems-card');
	const family = panel.locator('[data-subsystem="family"]');
	const modal = page.locator('.new-run-modal');

	await page.goto('/lab');
	await expect(prepare.or(quote)).toBeVisible();
	if (await prepare.isVisible()) await prepare.click();
	await expect(quote).toBeVisible({ timeout: 30_000 });
	allowMissingRuns = false;

	// Control run: family disabled, Iara is never born and Benedita lives.
	await page.locator('.topbar .primary-btn').click();
	await modal.locator('.scenario-option').filter({ hasText: 'Tide House' }).click();
	await expect(modal.locator('.branch-option:not(.subsystem-toggle)')).toHaveText([
		'wedding',
		'single'
	]);
	const toggles = modal.locator('.subsystem-toggle');
	await expect(toggles).toHaveCount(1);
	await expect(toggles.first()).toHaveAttribute('aria-pressed', 'true');
	await toggles.filter({ hasText: 'Família' }).click();
	await expect(toggles.first()).toHaveAttribute('aria-pressed', 'false');
	await modal.locator('.fork-actions .primary-btn').click();
	await expect(modal).toHaveCount(0);
	await expect(page.locator('.exp-title')).toHaveText('Tide House');
	await expect(family.locator('.status-chip')).toHaveText('desativado');
	await expect(panel.locator('.inactive-note')).toContainText('Iara');
	await page.locator('.advance-btn').filter({ hasText: 'Até o fim' }).click();
	await expect(digestLabel).toHaveText(/tick 24$/, { timeout: 45_000 });
	await expect(page.locator('.head-side .ok-chip')).toContainText('0 divergências');
	await expect(family).toContainText('Desativado neste run');
	await expect(panel.locator('.inactive-note')).toContainText('Iara');
	await expect(panel.locator('.inactive-note')).not.toContainText('Benedita');

	// Single branch: Benedita dies of old age, Rosa inherits house and savings,
	// Tomás, living alone, falls short on his expenses.
	await page.locator('.topbar .primary-btn').click();
	await modal.locator('.scenario-option').filter({ hasText: 'Tide House' }).click();
	await modal
		.locator('.branch-option:not(.subsystem-toggle)')
		.filter({ hasText: 'single' })
		.click();
	await expect(modal.locator('.subsystem-toggle[aria-pressed="true"]')).toHaveCount(1);
	await modal.locator('.fork-actions .primary-btn').click();
	await expect(modal).toHaveCount(0);
	await page.locator('.advance-btn').filter({ hasText: 'Até o fim' }).click();
	await expect(digestLabel).toHaveText(/tick 24$/, { timeout: 45_000 });
	await expect(page.locator('.head-side .ok-chip')).toContainText('0 divergências');
	await expect(family.locator('.status-chip')).toHaveText('ativo');
	await expect(panel.locator('.inactive-note')).toContainText('Benedita');
	await expect(panel.locator('.inactive-note')).not.toContainText('Iara');
	await expect(family).toContainText('Heranças');
	const estate = family.locator('.subsystem-row').filter({ hasText: 'herdeiros' });
	await expect(estate).toContainText('Benedita');
	await expect(estate).toContainText('herdeiros: Rosa 234');
	await expect(estate).toContainText('casa_mare → Rosa');
	await expect(estate).toContainText('dívida loan_mare quitada (120)');
	await expect(family.locator('.subsystem-row.warn')).toContainText('quarto_tomas');
	await expect(family.locator('.subsystem-row').filter({ hasText: 'Iara' }).first()).toContainText(
		'nasceu no tick 10'
	);

	// English keeps the run and translates the panel.
	await page.locator('.lang-btn').click();
	await expect(page).toHaveURL(/lang=en/);
	await expect(family).toContainText('Estates');
	await expect(family).toContainText('heirs: Rosa 234');

	expect(errors).toEqual([]);
});
