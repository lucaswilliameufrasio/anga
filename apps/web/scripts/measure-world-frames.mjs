// Desktop feasibility probe: render the /world PixiJS map in the browser
// engines a desktop shell would embed and sample frame intervals.
//   cd apps/web && BASE_URL=http://127.0.0.1:PORT node scripts/measure-world-frames.mjs OUT.json
// Chromium ≈ Electron; WebKit ≈ Tauri/wry on Linux (WebKitGTK) and macOS;
// Firefox for reference. Headless, so the numbers indicate whether the page
// renders and animates, not production frame rates.
import { chromium, firefox, webkit } from '@playwright/test';
import { writeFileSync } from 'node:fs';
import process from 'node:process';

const base = process.env.BASE_URL ?? 'http://127.0.0.1:3000';
const out = process.argv[2];
const results = {};
for (const [name, type] of Object.entries({ chromium, webkit, firefox })) {
	let browser;
	try {
		browser = await type.launch();
	} catch (error) {
		results[name] = {
			launch_error: String(error.message ?? error)
				.split('\n')
				.slice(0, 8)
				.join(' ')
		};
		console.log(name, JSON.stringify(results[name]));
		continue;
	}
	const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
	const errors = [];
	page.on('pageerror', (error) => errors.push(String(error)));
	try {
		await page.goto(`${base}/world?branch=festival&tick=0`);
		await page.locator('.inspector').waitFor({ timeout: 60_000 });
		await page.waitForTimeout(1500);
		await page
			.getByRole('button', { name: /Reproduzir|Play/ })
			.first()
			.click();
		const sample = await page.evaluate(
			() =>
				new Promise((resolve) => {
					const times = [];
					const start = performance.now();
					function frame(now) {
						times.push(now);
						if (now - start < 5000) requestAnimationFrame(frame);
						else resolve(times);
					}
					requestAnimationFrame(frame);
				})
		);
		const intervals = sample
			.slice(1)
			.map((t, i) => t - sample[i])
			.sort((a, b) => a - b);
		const pick = (q) => intervals[Math.min(intervals.length - 1, Math.floor(q * intervals.length))];
		const canvas = await page.evaluate(() => {
			const c = document.querySelector('canvas');
			return c ? { width: c.width, height: c.height } : null;
		});
		const tick = await page.locator('.timeline').innerText();
		results[name] = {
			version: browser.version(),
			frames: intervals.length,
			median_ms: Number(pick(0.5).toFixed(2)),
			p95_ms: Number(pick(0.95).toFixed(2)),
			canvas,
			advanced: !/tick 0\b/.test(tick),
			page_errors: errors
		};
	} catch (error) {
		results[name] = { version: browser.version(), error: String(error).slice(0, 300) };
	} finally {
		await browser.close();
	}
	console.log(name, JSON.stringify(results[name]));
}
if (out) writeFileSync(out, JSON.stringify(results, null, 2) + '\n');
