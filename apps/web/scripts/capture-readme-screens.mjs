// Capture the README screenshots from a running Angá web client.
//   BASE_URL=http://127.0.0.1:3000 node scripts/capture-readme-screens.mjs [outDir]
// Prepares the demo data through the UI itself ("Preparar experimento" and
// "Preparar mundo") and saves /, /world and /lab at 1440x900.
import { chromium } from '@playwright/test';
import path from 'node:path';
import process from 'node:process';

const base = process.env.BASE_URL ?? 'http://127.0.0.1:3000';
const outDir = path.resolve(process.argv[2] ?? '../../docs/screens');
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });

async function shot(name) {
	await page.waitForTimeout(1200);
	const file = path.join(outDir, name);
	await page.screenshot({ path: file });
	console.log(`saved ${file}`);
}

try {
	await page.goto(`${base}/lab`);
	const prepareLab = page.locator('.state-panel .primary-btn');
	const quote = page.locator('.dialogue-card blockquote');
	await prepareLab.or(quote).first().waitFor({ timeout: 30_000 });
	if (await prepareLab.isVisible()) await prepareLab.click();
	await quote.waitFor({ timeout: 60_000 });
	await shot('readme-lab-1440x900.png');

	await page.goto(`${base}/`);
	await page.locator('canvas').first().waitFor({ timeout: 30_000 });
	await shot('readme-jandaia-1440x900.png');

	await page.goto(`${base}/world`);
	const prepareWorld = page.locator('.state-card .primary');
	const inspector = page.locator('.inspector');
	await prepareWorld.or(inspector).first().waitFor({ timeout: 30_000 });
	if (await prepareWorld.isVisible()) await prepareWorld.click();
	await inspector.waitFor({ timeout: 60_000 });
	// Tick 9 of the festival branch: residents are moving between places.
	await page.goto(`${base}/world?engine=python&branch=festival&tick=9&resident=rosa`);
	await inspector.waitFor({ timeout: 30_000 });
	await shot('readme-world-1440x900.png');
} finally {
	await browser.close();
}
