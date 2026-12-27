import { test, expect, type APIRequestContext, type Page } from '@playwright/test';

/** Lab journey for the evaluator-only Models panel: usage, budgets and policies. */

interface Budget {
	call_limit: number | null;
	token_limit: number | null;
	calls_used: number;
	tokens_used: number;
	calls_remaining: number | null;
	tokens_remaining: number | null;
	exhausted: boolean;
}

interface Accounting {
	run_id: string;
	context_token_limit: number | null;
	budget: Budget;
	agents: Array<{
		agent_id: string;
		profile: { provider: string; model: string } | null;
		budget: Budget;
	}>;
}

type Engine = 'python' | 'rust';

const RUNS: Record<Engine, string> = { python: 'fd-receipt-py', rust: 'fd-receipt-rs' };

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

async function openLab(page: Page, state: { allowMissingRuns: boolean }, query = '') {
	const quote = page.locator('.dialogue-card blockquote');
	const prepare = page.locator('.state-panel .primary-btn');
	await page.goto(`/lab${query}`);
	await expect(prepare.or(quote)).toBeVisible();
	if (await prepare.isVisible()) await prepare.click();
	await expect(quote).toBeVisible({ timeout: 30_000 });
	state.allowMissingRuns = false;
}

async function accounting(request: APIRequestContext, engine: Engine): Promise<Accounting> {
	const runId = RUNS[engine];
	const response = await request.post(`/api/engine/${engine}/runs/${runId}/models/accounting`, {
		data: { version: 1, run_id: runId }
	});
	expect(response.status()).toBe(200);
	return (await response.json()) as Accounting;
}

async function clearRunBudget(request: APIRequestContext, engine: Engine): Promise<void> {
	const runId = RUNS[engine];
	const response = await request.post(`/api/engine/${engine}/runs/${runId}/models/budget`, {
		data: { version: 1, run_id: runId, agent_id: null, call_limit: null, token_limit: null }
	});
	expect(response.status()).toBe(200);
	const context = await request.post(`/api/engine/${engine}/runs/${runId}/models/context`, {
		data: { version: 1, run_id: runId, token_limit: null }
	});
	expect(context.status()).toBe(200);
}

/** Limits the context of a reply through the panel, then removes the limit. */
async function setAndClearContext(page: Page, engine: Engine, ptBR: boolean): Promise<void> {
	const panel = page.getByTestId('model-panel');
	const input = panel.getByTestId('model-context-limit');
	await input.fill('999');
	await panel.getByTestId('model-context-save').click();
	await expect(panel.getByTestId('model-context-error')).toContainText('1000');
	await input.fill('2000');
	await panel.getByTestId('model-context-save').click();
	await expect(panel.getByTestId('model-context-notice')).toHaveText(
		ptBR ? 'Contexto limitado a 2000 tokens.' : 'Context limited to 2000 tokens.'
	);
	expect((await accounting(page.request, engine)).context_token_limit).toBe(2000);
	await input.fill('');
	await panel.getByTestId('model-context-save').click();
	await expect(panel.getByTestId('model-context-notice')).toHaveText(
		ptBR ? 'Contexto sem limite.' : 'Context without a limit.'
	);
	expect((await accounting(page.request, engine)).context_token_limit).toBeNull();
}

/** Sets run limits through the panel and checks both the panel and the engine. */
async function setAndClearRunLimits(page: Page, engine: Engine, ptBR: boolean): Promise<void> {
	const panel = page.getByTestId('model-panel');
	const runBudget = panel.getByTestId('model-run-budget');
	await expect(runBudget).toBeVisible();

	await panel.getByTestId('model-scope').selectOption('');
	await panel.getByTestId('model-call-limit').fill('5');
	await panel.getByTestId('model-token-limit').fill('1000');
	await panel.getByTestId('model-save').click();
	await expect(panel.getByTestId('model-notice')).toHaveText(
		ptBR ? 'Limites salvos.' : 'Limits saved.'
	);

	const limited = await accounting(page.request, engine);
	expect(limited.budget.call_limit).toBe(5);
	expect(limited.budget.token_limit).toBe(1000);
	expect(limited.budget.calls_remaining).toBe(Math.max(0, 5 - limited.budget.calls_used));
	await expect(runBudget.getByTestId('model-run-calls')).toContainText(
		`${limited.budget.calls_used} / 5`
	);
	await expect(runBudget.getByTestId('model-run-calls')).toContainText(
		ptBR ? `restam ${limited.budget.calls_remaining}` : `${limited.budget.calls_remaining} left`
	);
	await expect(runBudget.getByTestId('model-run-tokens')).toContainText(
		`${limited.budget.tokens_used} / 1000`
	);
	await expect(panel.getByTestId('model-call-limit')).toHaveValue('5');

	await panel.getByTestId('model-clear').click();
	await expect(panel.getByTestId('model-notice')).toHaveText(
		ptBR ? 'Limites removidos.' : 'Limits cleared.'
	);
	const cleared = await accounting(page.request, engine);
	expect(cleared.budget.call_limit).toBeNull();
	expect(cleared.budget.token_limit).toBeNull();
	expect(cleared.budget.calls_remaining).toBeNull();
	await expect(runBudget.getByTestId('model-run-calls')).toContainText(
		ptBR ? 'sem limite' : 'no limit'
	);
	await expect(panel.getByTestId('model-call-limit')).toHaveValue('');
}

test.afterEach(async ({ request }) => {
	// Leave the shared demo runs without limits for every other spec.
	for (const engine of ['python', 'rust'] as const) {
		await clearRunBudget(request, engine);
	}
});

test('Models panel: run limits, per-resident policy and usage on both engines', async ({
	page
}) => {
	const { errors, state } = trackErrors(page);
	await openLab(page, state);

	const panel = page.getByTestId('model-panel');
	await expect(panel).toBeVisible();
	await expect(panel.locator('.panel-title')).toHaveText('Modelos');

	// Every resident is listed; carlos carries the demo model profile.
	const python = await accounting(page.request, 'python');
	for (const agent of python.agents) {
		await expect(panel.getByTestId(`model-resident-${agent.agent_id}`)).toBeVisible();
	}
	const carlos = python.agents.find((agent) => agent.agent_id === 'carlos');
	expect(carlos?.profile?.provider).toBe('local-policy-v1');
	await expect(panel.getByTestId('model-policy-carlos')).toContainText('local-policy-v1');
	const offline = python.agents.find((agent) => agent.profile === null);
	if (offline) {
		await expect(panel.getByTestId(`model-policy-${offline.agent_id}`)).toHaveText(
			'padrão offline (local-policy-v1)'
		);
	}

	// Invalid input is rejected in the browser without calling the engine.
	await panel.getByTestId('model-call-limit').fill('-1');
	await panel.getByTestId('model-save').click();
	await expect(panel.getByTestId('model-error')).toContainText('números inteiros');

	await setAndClearRunLimits(page, 'python', true);
	await setAndClearContext(page, 'python', true);

	// A per-resident limit for the profiled resident, then cleared.
	await panel.getByTestId('model-scope').selectOption('carlos');
	await panel.getByTestId('model-call-limit').fill('3');
	await panel.getByTestId('model-token-limit').fill('');
	await panel.getByTestId('model-save').click();
	await expect(panel.getByTestId('model-notice')).toHaveText('Limites salvos.');
	await expect(panel.getByTestId('model-calls-carlos')).toContainText('/ 3');
	const resident = await accounting(page.request, 'python');
	const carlosBudget = resident.agents.find((agent) => agent.agent_id === 'carlos')?.budget;
	expect(carlosBudget?.call_limit).toBe(3);
	expect(carlosBudget?.token_limit).toBeNull();
	await panel.getByTestId('model-clear').click();
	await expect(panel.getByTestId('model-notice')).toHaveText('Limites removidos.');
	await expect(panel.getByTestId('model-calls-carlos')).toContainText('sem limite');

	// English copy.
	await page.locator('.lang-btn').click();
	await expect(page).toHaveURL(/lang=en/);
	await expect(panel.locator('.panel-title')).toHaveText('Models');
	await expect(panel.getByTestId('model-run-budget')).toContainText('Run budget');

	// Rust engine, same journey in English.
	await openLab(page, state, '?engine=rust&run=fd-receipt-rs&lang=en');
	await expect(panel.locator('.panel-title')).toHaveText('Models');
	await setAndClearRunLimits(page, 'rust', false);
	await setAndClearContext(page, 'rust', false);

	expect(errors).toEqual([]);
});
