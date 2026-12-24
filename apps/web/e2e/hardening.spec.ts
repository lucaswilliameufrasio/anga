import { test, expect, type Page } from '@playwright/test';

async function ensureLab(page: Page) {
	await page.goto('/lab');
	const prepare = page.locator('.state-panel .primary-btn');
	const quote = page.locator('.dialogue-card blockquote');
	await expect(prepare.or(quote)).toBeVisible();
	if (await prepare.isVisible()) {
		await prepare.click();
	}
	await expect(quote).toBeVisible({ timeout: 30_000 });
}

async function smallTargets(
	page: Page,
	rootSelector: string
): Promise<Array<{ tag: string; label: string; width: number; height: number }>> {
	return await page.evaluate((root) => {
		const container = root === 'body' ? document.body : document.querySelector(root);
		if (!container) return [];
		const elements = Array.from(
			container.querySelectorAll<HTMLElement>(
				'button, a[href], input, select, textarea, [role="button"]'
			)
		);
		const offenders: Array<{ tag: string; label: string; width: number; height: number }> = [];
		for (const element of elements) {
			const style = getComputedStyle(element);
			if (style.display === 'none' || style.visibility === 'hidden') continue;
			const rect = element.getBoundingClientRect();
			if (rect.width === 0 || rect.height === 0) continue;
			if (rect.width < 43.5 || rect.height < 43.5) {
				offenders.push({
					tag: element.tagName.toLowerCase(),
					label:
						element.getAttribute('aria-label') ||
						element.textContent?.trim().replace(/\s+/g, ' ').slice(0, 40) ||
						element.className,
					width: Math.round(rect.width * 10) / 10,
					height: Math.round(rect.height * 10) / 10
				});
			}
		}
		return offenders;
	}, rootSelector);
}

test.describe('mobile touch targets', () => {
	test.use({ viewport: { width: 390, height: 844 } });

	test('all visible interactive controls are at least 44px', async ({ page }) => {
		await ensureLab(page);
		expect(await smallTargets(page, 'body')).toEqual([]);

		await page.locator('.topbar .primary-btn').click();
		await expect(page.locator('.new-run-modal')).toBeVisible();
		expect(await smallTargets(page, '.new-run-modal')).toEqual([]);
		await page.keyboard.press('Escape');
		await expect(page.locator('.new-run-modal')).toHaveCount(0);

		await page.locator('.fork-open').click();
		await expect(page.locator('.fork-modal')).toBeVisible();
		expect(await smallTargets(page, '.fork-modal')).toEqual([]);
		await page.keyboard.press('Escape');
		await expect(page.locator('.fork-modal')).toHaveCount(0);

		await page.goto('/?engine=python&run=fd-receipt-py&tick=10&resident=carlos');
		await expect(page.locator('.inspector .name')).toBeVisible({ timeout: 30_000 });
		expect(await smallTargets(page, 'body')).toEqual([]);

		await page.goto('/auth/signed-out');
		await expect(page.locator('.auth-cta')).toBeVisible();
		expect(await smallTargets(page, 'body')).toEqual([]);
		await page.goto('/auth/denied');
		await expect(page.locator('.auth-cta')).toBeVisible();
		expect(await smallTargets(page, 'body')).toEqual([]);
	});
});

test('keyboard navigation, modal focus trap and focus return', async ({ page }) => {
	await ensureLab(page);

	const newRunTrigger = page.locator('.topbar .primary-btn');
	await newRunTrigger.focus();
	await page.keyboard.press('Enter');
	const newRunModal = page.locator('.new-run-modal');
	await expect(newRunModal).toBeVisible();
	await expect(newRunModal).toHaveAttribute('role', 'dialog');
	await expect(newRunModal).toHaveAttribute('aria-modal', 'true');
	await expect
		.poll(() => page.evaluate(() => Boolean(document.activeElement?.closest('.new-run-modal'))))
		.toBe(true);
	for (let index = 0; index < 12; index += 1) {
		await page.keyboard.press('Tab');
		expect(
			await page.evaluate(() => Boolean(document.activeElement?.closest('.new-run-modal')))
		).toBe(true);
	}
	await page.keyboard.press('Escape');
	await expect(newRunModal).toHaveCount(0);
	await expect(newRunTrigger).toBeFocused();

	const forkTrigger = page.locator('.fork-open');
	await forkTrigger.focus();
	await page.keyboard.press('Enter');
	const forkModal = page.locator('.fork-modal');
	await expect(forkModal).toBeVisible();
	await expect(forkModal).toHaveAttribute('aria-modal', 'true');
	await expect
		.poll(() => page.evaluate(() => Boolean(document.activeElement?.closest('.fork-modal'))))
		.toBe(true);
	for (let index = 0; index < 12; index += 1) {
		await page.keyboard.press('Tab');
		expect(await page.evaluate(() => Boolean(document.activeElement?.closest('.fork-modal')))).toBe(
			true
		);
	}
	await page.keyboard.press('Escape');
	await expect(forkModal).toHaveCount(0);
	await expect(forkTrigger).toBeFocused();

	// Jandaia map hotspots and timeline are keyboard-operable buttons.
	await page.goto('/?engine=python&run=fd-receipt-py&tick=10&resident=carlos');
	await expect(page.locator('.inspector .name')).toHaveText('Carlos');
	const joaoHotspot = page.locator('.hotspot[aria-label*="João"]');
	await joaoHotspot.focus();
	await page.keyboard.press('Enter');
	await expect(page.locator('.inspector .name')).toHaveText('João');
	const tickButton = page.locator('.timeline .tick').nth(4);
	await tickButton.focus();
	await page.keyboard.press('Enter');
	await expect(page.locator('.status b')).toHaveText('tick 4');
});

test('reduced motion disables pulses and transitions', async ({ page }) => {
	await page.emulateMedia({ reducedMotion: 'reduce' });
	await ensureLab(page);
	await page.goto('/?engine=python&run=fd-receipt-py&tick=10&resident=carlos');
	await expect(page.locator('.inspector .name')).toHaveText('Carlos');
	const timings = await page.evaluate(() => {
		const parseMs = (value: string) => {
			if (value.endsWith('ms')) return Number.parseFloat(value);
			if (value.endsWith('s')) return Number.parseFloat(value) * 1000;
			return Number.parseFloat(value);
		};
		const ring = document.querySelector('.ring');
		const lang = document.querySelector('.lang-btn');
		return {
			prefersReduced: window.matchMedia('(prefers-reduced-motion: reduce)').matches,
			ringAnimationMs: ring ? parseMs(getComputedStyle(ring).animationDuration) : null,
			langTransitionMs: lang ? parseMs(getComputedStyle(lang).transitionDuration) : null
		};
	});
	expect(timings.prefersReduced).toBe(true);
	expect(timings.ringAnimationMs).not.toBeNull();
	expect(timings.ringAnimationMs ?? 1).toBeLessThan(1);
	expect(timings.langTransitionMs).not.toBeNull();
	expect(timings.langTransitionMs ?? 1).toBeLessThan(1);
});

test.describe('world map mobile', () => {
	test.use({ viewport: { width: 390, height: 844 } });

	test('world controls meet the 44px target size', async ({ page }) => {
		await page.goto('/world');
		const prepare = page.locator('.state-card .primary');
		const inspector = page.locator('.inspector');
		await expect(prepare.or(inspector)).toBeVisible({ timeout: 30_000 });
		if (await prepare.isVisible()) await prepare.click();
		await expect(inspector).toBeVisible({ timeout: 60_000 });
		expect(await smallTargets(page, 'body')).toEqual([]);
	});
});

test('long scenario timeline keeps one row per engine and fits the page', async ({ page }) => {
	await page.goto('/lab');
	await expect(page.locator('.exp-title').first()).toBeVisible({ timeout: 30_000 });
	await page.locator('.topbar .primary-btn').click();
	const modal = page.locator('.new-run-modal');
	await modal.locator('.scenario-option').filter({ hasText: 'Quay Days' }).click();
	await modal.locator('.fork-actions .primary-btn').click();
	await expect(page.locator('.exp-title').first()).toHaveText('Quay Days', { timeout: 30_000 });

	for (const width of [1440, 390]) {
		await page.setViewportSize({ width, height: 900 });
		await expect
			.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth))
			.toBeLessThanOrEqual(0);
		const rows = await page.locator('.timeline-panel .lane').evaluateAll((lanes) =>
			lanes.map((lane) => {
				const tops = [...lane.querySelectorAll('.cell')].map((cell) =>
					Math.round(cell.getBoundingClientRect().top)
				);
				return { cells: tops.length, rows: new Set(tops).size };
			})
		);
		expect(rows).toEqual([
			{ cells: 31, rows: 1 },
			{ cells: 31, rows: 1 }
		]);
	}
});
