import { test, expect, type Page } from '@playwright/test';

function trackErrors(page: Page) {
	const errors: string[] = [];
	const state = { allowMissingRuns: true };
	page.on('pageerror', (error) => errors.push(`pageerror: ${error.message}`));
	page.on('console', (message) => {
		if (message.type() === 'error' && !message.text().startsWith('Failed to load resource:')) {
			errors.push(`console: ${message.text()}`);
		}
	});
	page.on('response', (response) => {
		if (response.status() < 400) return;
		const expectedMissing =
			state.allowMissingRuns &&
			response.status() === 404 &&
			/\/api\/engine\/(python|rust)\/runs\/[^/]+\/state$/.test(response.url());
		if (!expectedMissing) errors.push(`http ${response.status()} ${response.url()}`);
	});
	return { errors, state };
}

async function openLab(page: Page) {
	const quote = page.locator('.dialogue-card blockquote');
	const prepare = page.locator('.state-panel .primary-btn');
	await page.goto('/lab');
	await expect(prepare.or(quote)).toBeVisible();
	if (await prepare.isVisible()) await prepare.click();
	await expect(quote).toBeVisible({ timeout: 30_000 });
}

async function newRun(page: Page, scenario: string, branch: string, disable: string[] = []) {
	await page.locator('.topbar .primary-btn').click();
	const modal = page.locator('.new-run-modal');
	await modal.locator('.scenario-option').filter({ hasText: scenario }).click();
	await modal.locator('.branch-option:not(.subsystem-toggle)').filter({ hasText: branch }).click();
	for (const name of disable) {
		await modal.locator('.subsystem-toggle').filter({ hasText: name }).click();
		await expect(modal.locator('.subsystem-toggle').filter({ hasText: name })).toHaveAttribute(
			'aria-pressed',
			'false'
		);
	}
	await modal.locator('.fork-actions .primary-btn').click();
	await expect(modal).toHaveCount(0);
	await expect(page.locator('.exp-title')).toHaveText(scenario);
}

async function runToEnd(page: Page) {
	await page.locator('.advance-btn').filter({ hasText: 'Até o fim' }).click();
	await expect(page.locator('.digest-box .side-label')).toHaveText(/tick 24$/, { timeout: 45_000 });
	await expect(page.locator('.head-side .ok-chip')).toContainText('0 divergências');
}

test('Harbor Fever health panel, rest branch and disabled control', async ({ page }) => {
	const { errors, state } = trackErrors(page);
	const panel = page.locator('.subsystems-card');
	const health = panel.locator('[data-subsystem="health"]');
	await openLab(page);
	state.allowMissingRuns = false;

	// Control: health disabled, so nobody falls ill and nobody is cared for.
	await newRun(page, 'Harbor Fever', 'work', ['Saúde']);
	await expect(health.locator('.status-chip')).toHaveText('desativado');
	await runToEnd(page);
	await expect(health).toContainText('Desativado neste run');

	// Work branch: the fever spreads from Tomás to the boat and the market.
	await newRun(page, 'Harbor Fever', 'work');
	await expect(health.locator('.status-chip')).toHaveText('ativo');
	await runToEnd(page);
	await expect(health).toContainText('Infecções');
	await expect(health.locator('.subsystem-row').first()).toContainText('5');
	await expect(health).toContainText('pegou de Tomás em boat');

	// Rest branch: Tomás stays home, loses part of a wage and nobody else gets sick.
	await newRun(page, 'Harbor Fever', 'rest');
	await runToEnd(page);
	await expect(health.locator('.subsystem-row').first()).toContainText('1');
	await expect(health).toContainText('1 salário(s) retido(s)');
	await expect(health).toContainText('2 visita(s) de cuidado');

	// English labels.
	await page.locator('.lang-btn').click();
	await expect(page).toHaveURL(/lang=en/);
	await expect(health).toContainText('Infections');
	await expect(health).toContainText('1 wage(s) held back');

	expect(errors).toEqual([]);
});

test('Storm Season disasters panel, warnings and disabled control', async ({ page }) => {
	const { errors, state } = trackErrors(page);
	const panel = page.locator('.subsystems-card');
	const disasters = panel.locator('[data-subsystem="disasters"]');
	await openLab(page);
	state.allowMissingRuns = false;

	await newRun(page, 'Storm Season', 'alone', ['Desastres']);
	await expect(disasters.locator('.status-chip')).toHaveText('desativado');
	await runToEnd(page);
	await expect(disasters).toContainText('Desativado neste run');

	await newRun(page, 'Storm Season', 'alone');
	await expect(disasters.locator('.status-chip')).toHaveText('ativo');
	await runToEnd(page);
	await expect(disasters).toContainText('Ocorrências');
	await expect(disasters).toContainText('Enchente · gravidade 3/3');
	await expect(disasters).toContainText('sem aviso');
	await expect(disasters).toContainText('rui_hut');
	await expect(disasters.locator('.subsystem-events')).toContainText('Tempestade atinge a cidade');

	await newRun(page, 'Storm Season', 'neighbours');
	await runToEnd(page);
	await expect(disasters.locator('.subsystem-events')).toContainText('Tempestade atinge a cidade');

	await page.locator('.lang-btn').click();
	await expect(page).toHaveURL(/lang=en/);
	await expect(disasters).toContainText('Strikes');
	await expect(disasters).toContainText('Flood · severity 3/3');

	expect(errors).toEqual([]);
});

test('Town Year shows every society subsystem at once', async ({ page }) => {
	const { errors, state } = trackErrors(page);
	const panel = page.locator('.subsystems-card');
	const names = [
		'civics',
		'culture',
		'disasters',
		'education',
		'family',
		'health',
		'reputation',
		'residency'
	];
	await openLab(page);
	state.allowMissingRuns = false;

	await newRun(page, 'Town Year', 'strangers');
	await runToEnd(page);
	for (const name of names) {
		await expect(panel.locator(`[data-subsystem="${name}"] .status-chip`)).toHaveText('ativo');
	}
	for (const width of [1440, 768, 390]) {
		await page.setViewportSize({ width, height: 900 });
		const overflow = await page.evaluate(
			() => document.documentElement.scrollWidth - document.documentElement.clientWidth
		);
		expect(overflow).toBeLessThanOrEqual(0);
	}
	expect(errors).toEqual([]);
});
