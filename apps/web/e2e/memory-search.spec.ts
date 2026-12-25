import { test, expect, type Page } from '@playwright/test';

/** Create a semantic run in the Lab and search what a resident remembers. */

function trackErrors(page: Page) {
	const errors: string[] = [];
	page.on('pageerror', (error) => errors.push(`pageerror: ${error.message}`));
	page.on('console', (message) => {
		if (message.type() === 'error' && !message.text().startsWith('Failed to load resource:')) {
			errors.push(`console: ${message.text()}`);
		}
	});
	return errors;
}

async function openLab(page: Page, query = '') {
	const quote = page.locator('.dialogue-card blockquote');
	const prepare = page.locator('.state-panel .primary-btn');
	await page.goto(`/lab${query}`);
	await expect(prepare.or(quote)).toBeVisible();
	if (await prepare.isVisible()) await prepare.click();
	await expect(quote).toBeVisible({ timeout: 30_000 });
}

test('semantic run: create, advance and search on both engines', async ({ page }) => {
	const errors = trackErrors(page);
	await openLab(page);
	await page.getByRole('button', { name: 'Nova execução' }).click();
	const toggle = page.getByTestId('new-run-semantic');
	await expect(toggle).toBeEnabled();
	await expect(toggle).toHaveAttribute('aria-pressed', 'false');
	await toggle.click();
	await expect(toggle).toHaveAttribute('aria-pressed', 'true');
	await page.getByRole('button', { name: 'Criar execução' }).click();
	await expect(page.locator('.new-run-modal')).toBeHidden();

	const panel = page.getByTestId('memory-search');
	await expect(panel.getByTestId('memory-search-mode')).toHaveText('por significado');
	// Tick 0: nothing to remember yet.
	await expect(panel.getByRole('searchbox')).toBeDisabled();

	// The model server is off: the run stays put and the page says what to do.
	await page.route('**/advance', (route) => route.fulfill({ status: 502, json: {} }));
	await page.getByRole('button', { name: 'Até o fim' }).click();
	await expect(page.getByText('Um modelo não respondeu')).toBeVisible();
	await page.unroute('**/advance');
	await page.getByRole('button', { name: 'Até o fim' }).click();
	await expect(panel.getByRole('searchbox')).toBeEnabled({ timeout: 30_000 });
	const answers: string[][] = [];
	for (const engine of ['Python', 'Rust']) {
		await page.locator('button.run', { hasText: 'live-' }).filter({ hasText: engine }).click();
		await expect(panel.getByTestId('memory-search-mode')).toHaveText('por significado');
		await panel.getByRole('searchbox').fill('quem quitou?');
		await panel.getByRole('button', { name: 'Buscar' }).click();
		const results = panel.getByTestId('memory-search-results').locator('li');
		await expect(results.first()).toContainText('I received 2000 units');
		answers.push(await results.allTextContents());
	}
	expect(answers[0]).toEqual(answers[1]);

	// Another resident: old results go away, and only that mind is searched.
	await page.locator('.resident-tab', { hasText: 'Maria' }).click();
	await expect(panel.getByTestId('memory-search-results')).toBeHidden();
	await panel.getByRole('button', { name: 'Buscar' }).click();
	await expect(panel.getByTestId('memory-search-results')).toBeVisible();
	await expect(panel).not.toContainText('I received 2000 units');
	expect(errors).toEqual([]);
});

test('default run searches by words; the option is off without the model', async ({ page }) => {
	const errors = trackErrors(page);
	await page.route('**/api/embeddings', (route) => route.fulfill({ json: { available: false } }));
	await openLab(page, '?lang=en');
	const panel = page.getByTestId('memory-search');
	await expect(panel.getByTestId('memory-search-mode')).toHaveText('by words');
	const box = panel.getByRole('searchbox');
	await box.fill('received units');
	await box.press('Enter');
	await expect(panel.getByTestId('memory-search-results').locator('li').first()).toBeVisible();
	await box.fill('市場');
	await box.press('Enter');
	await expect(panel.getByTestId('memory-search-error')).toContainText('by words');

	await page.route('**/memories/retrieve', (route) => route.fulfill({ status: 502, json: {} }));
	await box.fill('money');
	await box.press('Enter');
	await expect(panel.getByTestId('memory-search-error')).toContainText('make dist-embeddings');

	await page.getByRole('button', { name: 'New run' }).click();
	await expect(page.getByTestId('new-run-semantic')).toBeDisabled();
	await expect(page.locator('.new-run-modal')).toContainText('make dist-embeddings');
	expect(errors).toEqual([]);
});
