import { test, expect, type APIRequestContext } from '@playwright/test';

type Engine = 'python' | 'rust';

async function post<T>(
	request: APIRequestContext,
	engine: Engine,
	path: string,
	body: Record<string, unknown>
): Promise<T> {
	const response = await request.post(`/api/engine/${engine}/${path}`, {
		headers: { 'content-type': 'application/json' },
		data: body
	});
	expect(response.status(), `${engine} ${path}`).toBe(200);
	return (await response.json()) as T;
}

async function commitsOf(request: APIRequestContext, engine: Engine, runId: string) {
	const state = await post<{ current_tick: number }>(request, engine, `runs/${runId}/state`, {
		version: 1,
		run_id: runId
	});
	const stream = await post<{ entries: Array<{ kind: string; tick: number }> }>(
		request,
		engine,
		`runs/${runId}/stream`,
		{ version: 1, run_id: runId, after_seq: 0, limit: 1000 }
	);
	const timings = await post<{ ticks: Array<{ tick: number }> }>(
		request,
		engine,
		`runs/${runId}/timings`,
		{ version: 1, run_id: runId }
	);
	return {
		tick: state.current_tick,
		checkpoints: stream.entries
			.filter((entry) => entry.kind === 'checkpoint')
			.map((entry) => entry.tick),
		timedTicks: timings.ticks.map((item) => item.tick)
	};
}

test('pair step survives an aborted response and a reload without advancing twice', async ({
	page
}) => {
	test.setTimeout(150_000);
	const errors: string[] = [];
	page.on('pageerror', (error) => errors.push(error.message));

	await page.goto('/lab/paired');
	await expect(page.getByTestId('sync-state')).toHaveAttribute('data-sync', /complete|synced/);

	await page.getByRole('button', { name: 'Criar par' }).click();
	await expect(page).toHaveURL(/py=live-receipt-py-/);
	await expect(page.getByTestId('sync-state')).toHaveAttribute('data-sync', 'synced');
	await expect(page.getByTestId('pair-tick')).toHaveText('0');
	const url = new URL(page.url());
	const runs = { python: url.searchParams.get('py')!, rust: url.searchParams.get('rs')! };
	expect(runs.rust).toMatch(/^live-receipt-rs-/);

	// The Python engine commits the step, but the browser never reads the response.
	let intercepted = 0;
	const advanceRoute = '**/api/engine/python/runs/*/advance';
	await page.route(advanceRoute, async (route) => {
		intercepted += 1;
		const body = route.request().postDataJSON() as Record<string, unknown>;
		expect(body).toMatchObject({ until_tick: 1, request_id: 'pair-t1', expected_tick: 0 });
		await route.fetch();
		await route.abort('connectionreset');
	});
	await page.getByRole('button', { name: 'Passo pareado' }).click();
	await expect(page.getByTestId('sync-state')).toHaveAttribute('data-sync', 'failed');
	await expect(page.getByRole('button', { name: 'Retomar Python' })).toBeVisible();
	expect(intercepted).toBe(1);
	await page.unroute(advanceRoute);
	expect((await commitsOf(page.request, 'python', runs.python)).tick).toBe(1);

	// Reload mid-step: the stored pending step re-sends the same request id.
	await page.reload();
	await expect(page.getByTestId('pair-notice')).toContainText('tick 1');
	await expect(page.getByTestId('sync-state')).toHaveAttribute('data-sync', 'synced');
	await expect(page.getByTestId('pair-tick')).toHaveText('1');
	await expect(page.getByTestId('receipt-python')).toContainText('pair-t1');
	await expect(page.getByTestId('receipt-python').locator('[data-replayed="true"]')).toBeVisible();
	await expect(page.getByTestId('digest-python')).toHaveText('digests iguais');

	for (const engine of ['python', 'rust'] as const) {
		const commits = await commitsOf(page.request, engine, runs[engine]);
		expect(commits, `${engine} advanced exactly once`).toEqual({
			tick: 1,
			checkpoints: [0, 1],
			timedTicks: [1]
		});
	}

	// Mixed ownership: Carlos goes from model profile to a human slot in both engines.
	const carlos = page.locator('[data-agent="carlos"]');
	await expect(carlos.locator('[data-owner]')).toHaveText(['modelo', 'modelo']);
	await expect(page.locator('[data-agent="maria"] [data-owner]')).toHaveText([
		'política',
		'política'
	]);
	await page.getByRole('button', { name: 'Assumir Carlos como humano nos dois motores' }).click();
	await expect(carlos.locator('[data-owner]')).toHaveText(['humano', 'humano']);

	// Run to the end: the tick-10 question awaits the human instead of a model reply.
	await page.getByRole('button', { name: 'Até o fim' }).click();
	await expect(page.getByTestId('sync-state')).toHaveAttribute('data-sync', 'complete', {
		timeout: 90_000
	});
	await expect(page.getByTestId('pair-tick')).toHaveText('10');
	await expect(page.locator('.replies li.awaiting')).toContainText(
		'Carlos deve uma resposta a Maria · tick 10'
	);
	await expect(page.getByTestId('imbalance-ratio')).toContainText('×');

	for (const engine of ['python', 'rust'] as const) {
		const commits = await commitsOf(page.request, engine, runs[engine]);
		expect(commits.tick).toBe(10);
		expect(commits.timedTicks).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]);
		const checkpoint = await post<{
			snapshot: { events: Array<{ kind: string; event_id: string }> };
		}>(page.request, engine, `runs/${runs[engine]}/checkpoints/query`, {
			version: 1,
			run_id: runs[engine],
			tick: 10
		});
		const ids = checkpoint.snapshot.events.map((event) => `${event.kind}:${event.event_id}`);
		expect(ids).toContain('reply_awaiting:await_question_carlos');
		expect(ids).not.toContain('dialogue:reply_question_carlos');
	}
	expect(errors).toEqual([]);
});
