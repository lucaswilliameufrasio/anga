import { test, expect, type Page } from '@playwright/test';

/** Lab journeys for the civics, reputation and culture subsystems. */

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

async function openLab(page: Page, state: { allowMissingRuns: boolean }) {
	const quote = page.locator('.dialogue-card blockquote');
	const prepare = page.locator('.state-panel .primary-btn');
	await page.goto('/lab');
	await expect(prepare.or(quote)).toBeVisible();
	if (await prepare.isVisible()) await prepare.click();
	await expect(quote).toBeVisible({ timeout: 30_000 });
	state.allowMissingRuns = false;
}

async function newRun(
	page: Page,
	scenario: string,
	branch: string,
	disable: string[] = []
): Promise<void> {
	await page.locator('.topbar .primary-btn').click();
	const modal = page.locator('.new-run-modal');
	await modal.locator('.scenario-option').filter({ hasText: scenario }).click();
	await modal.locator('.branch-option:not(.subsystem-toggle)').filter({ hasText: branch }).click();
	for (const label of disable) {
		const toggle = modal.locator('.subsystem-toggle').filter({ hasText: label });
		await toggle.click();
		await expect(toggle).toHaveAttribute('aria-pressed', 'false');
	}
	await modal.locator('.fork-actions .primary-btn').click();
	await expect(modal).toHaveCount(0);
	await expect(page.locator('.exp-title')).toHaveText(scenario);
}

async function runToEnd(page: Page, lastTick: number) {
	await page.locator('.advance-btn').filter({ hasText: 'Até o fim' }).click();
	await expect(page.locator('.digest-box .side-label')).toHaveText(
		new RegExp(`tick ${lastTick}$`),
		{
			timeout: 60_000
		}
	);
	await expect(page.locator('.head-side .ok-chip')).toContainText('0 divergências');
}

test('Harbor Vote: the market talk elects Lia and her fine becomes law', async ({ page }) => {
	const { errors, state } = trackErrors(page);
	const panel = page.locator('.subsystems-card');
	const civics = panel.locator('[data-subsystem="civics"]');
	await openLab(page, state);

	// Disabled control: no election, the panel says why.
	await newRun(page, 'Harbor Vote', 'pier-rally', ['Cívico']);
	await expect(civics.locator('.status-chip')).toHaveText('desativado');
	await runToEnd(page, 20);
	await expect(civics).toContainText('Desativado neste run');

	await newRun(page, 'Harbor Vote', 'market-talk');
	await expect(civics.locator('.status-chip')).toHaveText('ativo');
	await runToEnd(page, 20);
	await expect(civics).toContainText('No cargo');
	await expect(civics.locator('.subsystem-row').first()).toContainText('Lia');
	await expect(civics).toContainText('Eleição · tick 10');
	await expect(civics).toContainText('Multa 15 → 60');
	await expect(civics.locator('.subsystem-events')).toContainText(
		'Imposto de 5% recolhido: 89 unidades'
	);

	await page.locator('.lang-btn').click();
	await expect(page).toHaveURL(/lang=en/);
	await expect(civics).toContainText('In office');
	await expect(civics).toContainText('Fine 15 → 60');
	expect(errors).toEqual([]);
});

test('Net Rumor: a witness corrects the rumor and hearsay never beats sight', async ({ page }) => {
	const { errors, state } = trackErrors(page);
	const reputation = page.locator('.subsystems-card [data-subsystem="reputation"]');
	await openLab(page, state);
	await newRun(page, 'Net Rumor', 'corrected');
	await runToEnd(page, 16);
	await expect(reputation.locator('.status-chip')).toHaveText('ativo');
	await expect(reputation).toContainText('Credibilidade');
	await expect(reputation).toContainText('viu com os próprios olhos');
	await expect(reputation).toContainText('ouviu de Noemi');
	await expect(reputation.locator('.subsystem-events')).toContainText('Ouviram Noemi');

	await page.locator('.lang-btn').click();
	await expect(page).toHaveURL(/lang=en/);
	await expect(reputation).toContainText('saw it first-hand');
	await expect(reputation).toContainText('Who believes what');
	expect(errors).toEqual([]);
});

test('Lantern Tide: open walks bring Noemi to the Lantern Path', async ({ page }) => {
	const { errors, state } = trackErrors(page);
	const culture = page.locator('.subsystems-card [data-subsystem="culture"]');
	await openLab(page, state);
	await newRun(page, 'Lantern Tide', 'open-walks');
	await runToEnd(page, 20);
	await expect(culture.locator('.status-chip')).toHaveText('ativo');
	await expect(culture).toContainText('Fé · Caminho das Lanternas');
	await expect(
		culture.locator('.subsystem-section').filter({ hasText: 'Fé · Caminho das Lanternas' })
	).toContainText('Noemi');
	await expect(culture).toContainText('Tolerância');

	await page.locator('.lang-btn').click();
	await expect(page).toHaveURL(/lang=en/);
	await expect(culture).toContainText('Faith · Lantern Path');
	expect(errors).toEqual([]);
});
