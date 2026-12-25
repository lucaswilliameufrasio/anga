import { test, expect } from '@playwright/test';

test('Footbridge world: closed crossing, detour and need memories in PT-BR and EN', async ({
	page
}) => {
	const errors: string[] = [];
	page.on('pageerror', (error) => errors.push(`pageerror: ${error.message}`));
	page.on('console', (message) => {
		if (message.type() === 'error' && !message.text().startsWith('Failed to load resource:')) {
			errors.push(`console: ${message.text()}`);
		}
	});
	page.on('response', (response) => {
		const missingRun =
			response.status() === 404 && /\/runs\/(qd|fb)-[a-z]+-(py|rs)\/state$/.test(response.url());
		if (response.status() >= 400 && !missingRun) {
			errors.push(`http ${response.status()} ${response.url()}`);
		}
	});

	const inspector = page.locator('.inspector');
	const prepare = page.locator('.state-card .primary');
	const slider = page.locator('.timeline input[type=range]');
	const scenarios = page.locator('.scenario-switch').first();
	const legend = page.getByTestId('world-legend');
	const memories = page.getByTestId('need-memories');

	// Quay Days stays the default without a query string.
	await page.goto('/world');
	await expect(scenarios).toBeVisible({ timeout: 30_000 });
	await expect(scenarios.locator('button[aria-pressed="true"]')).toHaveText('Quay Days');
	await expect(page.locator('.crumb em')).toContainText('Quay Days');

	// Switch to the footbridge scenario, preparing its runs when needed.
	await scenarios.locator('button', { hasText: 'Passarela' }).click();
	await expect(prepare.or(inspector)).toBeVisible({ timeout: 30_000 });
	if (await prepare.isVisible()) await prepare.click();
	await expect(inspector).toBeVisible({ timeout: 60_000 });
	await expect(page).toHaveURL(/scenario=footbridge/);
	await expect(page.locator('.crumb em')).toContainText('Passarela');
	await expect(page.locator('.world-map canvas')).toBeVisible();
	await expect(page.locator('.resident-btn')).toHaveCount(2);

	// Open branch: the river and its footbridge are on the map.
	await expect(legend).toContainText('Rio');
	await expect(legend).toContainText('Passarela');
	await expect(legend).not.toContainText('Passagem fechada');

	// Closed branch: the barrier replaces the footbridge after tick 3.
	await page.locator('.segmented button', { hasText: 'fechada' }).click();
	await expect(page).toHaveURL(/branch=closed/);
	await slider.fill('12');
	await expect(page.locator('.resident-card .episode')).toHaveText('Com fome desde o tick 6');
	await expect(legend.locator('[data-kind="closed"]')).toHaveText('Passagem fechada');
	await expect(legend.locator('[data-kind="bridge"]')).toHaveCount(0);

	// After the relief at tick 23, Cauã remembers the long wait.
	await slider.fill('24');
	await expect(page.locator('.clock')).toContainText('Dia 2 · 06:00');
	await page.locator('.resident-btn', { hasText: 'Cauã' }).click();
	await expect(page.locator('.resident-card .episode')).toHaveCount(0);
	await expect(memories).toContainText('I finally ate at Mercado da margem after 17 hours hungry.');
	await expect(memories).toContainText('I got hungry at Estaleiro.');
	await expect(memories).toContainText('evidência: relief_caua_satiety_23');
	await expect(memories.locator('li[data-kind="relief"]')).toContainText('emoção: alívio');
	await expect(memories.locator('li[data-kind="need"]')).toContainText('emoção: aperto');
	const events = page.locator('.events').first();
	await expect(events).toContainText('enfim comeu em Mercado da margem após 17 h com fome');
	await expect(events).toContainText('passagem fechada em (6, 2)');
	await expect(inspector.locator('.parity')).toHaveText(/Python = Rust no tick 24/);
	await expect(page.locator('table.compare thead')).toContainText('aberta');
	await expect(page.locator('table.compare thead')).toContainText('fechada');

	// Bia never learns about Cauã's hunger.
	await page.locator('.resident-btn', { hasText: 'Bia' }).click();
	await expect(inspector).not.toContainText('17 hours hungry');

	// English keeps the scenario, branch and tick.
	await page.locator('.resident-btn', { hasText: 'Cauã' }).click();
	await page.locator('.lang-btn').click();
	await expect(page).toHaveURL(/lang=en/);
	await expect(page).toHaveURL(/scenario=footbridge/);
	await expect(page.locator('.clock')).toContainText('Day 2 · 06:00');
	await expect(scenarios.locator('button[aria-pressed="true"]')).toHaveText('Footbridge');
	await expect(page.locator('.segmented button[aria-pressed="true"]').first()).toHaveText('closed');
	await expect(legend.locator('[data-kind="closed"]')).toHaveText('Closed crossing');
	await expect(inspector).toContainText("Cauã's need memories");
	await expect(memories).toContainText('evidence: relief_caua_satiety_23');
	await expect(memories.locator('li[data-kind="relief"]')).toContainText('emotion: relief');
	await expect(page.locator('.events').first()).toContainText(
		'finally ate at Mercado da margem after 17 h hungry'
	);

	expect(errors).toEqual([]);
});

test('Lab links a footbridge run to its world map', async ({ page }) => {
	const errors: string[] = [];
	page.on('pageerror', (error) => errors.push(`pageerror: ${error.message}`));
	page.on('response', (response) => {
		const missingRun =
			response.status() === 404 &&
			/\/api\/engine\/(python|rust)\/runs\/[^/]+\/state$/.test(response.url());
		if (response.status() >= 400 && !missingRun) {
			errors.push(`http ${response.status()} ${response.url()}`);
		}
	});
	const prepare = page.locator('.state-panel .primary-btn');
	const quote = page.locator('.dialogue-card blockquote');

	await page.goto('/lab');
	await expect(prepare.or(quote)).toBeVisible({ timeout: 30_000 });
	if (await prepare.isVisible()) await prepare.click();
	await expect(quote).toBeVisible({ timeout: 30_000 });

	await page.locator('.topbar .primary-btn').click();
	const modal = page.locator('.new-run-modal');
	await modal.locator('.scenario-option').filter({ hasText: 'Passarela' }).click();
	await expect(modal.locator('.branch-option')).toHaveText(['open', 'closed']);
	await modal.locator('.fork-actions .primary-btn').click();
	await expect(modal).toHaveCount(0);
	await expect(page.locator('.exp-title')).toHaveText('Passarela');
	await expect(page.locator('.resident-tab')).toHaveText(['Cauã', 'Bia']);
	const jump = page.locator('.jump-btn');
	await expect(jump).toHaveAttribute('href', /\/world\?scenario=footbridge$/);
	await jump.click();
	await expect(page.locator('.scenario-switch button[aria-pressed="true"]').first()).toHaveText(
		'Passarela'
	);

	expect(errors).toEqual([]);
});
