<script lang="ts">
	import { auth } from '#lib/auth.svelte';
	import type { MessageKey } from '#lib/i18n';
	import { EngineError } from '#lib/engine/client';
	import {
		loadModelAccounting,
		parseContextLimit,
		parseLimit,
		setModelBudget,
		setModelContext,
		type ModelAccounting,
		type ModelBudget
	} from '#lib/engine/models';
	import type { EngineId } from '#lib/engine/types';

	interface Props {
		engine: EngineId;
		runId: string;
		/** Changes whenever the run advances, so usage is refetched. */
		currentTick: number;
		names: Record<string, string>;
		t: (key: MessageKey, vars?: Record<string, string | number>) => string;
	}

	let { engine, runId, currentTick, names, t }: Props = $props();

	// Model policies, usage and budgets are evaluator metadata: participants get
	// no panel and no request (the proxy also denies these paths to them).
	const evaluator = $derived(
		auth.loaded && !(auth.mode === 'oidc' && auth.membership?.role === 'participant')
	);

	let accounting = $state<ModelAccounting | null>(null);
	let loadError = $state('');
	let scope = $state('');
	let callInput = $state('');
	let tokenInput = $state('');
	let saving = $state(false);
	let formError = $state('');
	let notice = $state('');
	let contextInput = $state('');
	let contextError = $state('');
	let contextNotice = $state('');
	let requestSeq = 0;

	const profiled = $derived(
		(accounting?.agents ?? []).filter((agent) => agent.profile !== null).map((a) => a.agent_id)
	);

	function scopeBudget(data: ModelAccounting | null, agentId: string): ModelBudget | null {
		if (!data) return null;
		if (agentId === '') return data.budget;
		return data.agents.find((agent) => agent.agent_id === agentId)?.budget ?? null;
	}

	function fillInputs(data: ModelAccounting | null, agentId: string) {
		const budget = scopeBudget(data, agentId);
		callInput = budget?.call_limit === null || !budget ? '' : String(budget.call_limit);
		tokenInput = budget?.token_limit === null || !budget ? '' : String(budget.token_limit);
	}

	async function reload(targetEngine: EngineId, targetRun: string, refill: boolean) {
		const seq = ++requestSeq;
		try {
			const data = await loadModelAccounting(targetEngine, targetRun);
			if (seq !== requestSeq) return;
			accounting = data;
			loadError = '';
			if (scope !== '' && !data.agents.some((a) => a.agent_id === scope && a.profile)) {
				scope = '';
				refill = true;
			}
			if (refill) {
				fillInputs(data, scope);
				contextInput = data.context_token_limit === null ? '' : String(data.context_token_limit);
			}
		} catch (error) {
			if (seq !== requestSeq) return;
			accounting = null;
			loadError = error instanceof Error ? error.message : String(error);
		}
	}

	let lastKey = '';
	$effect(() => {
		if (!evaluator) return;
		const key = `${engine}/${runId}`;
		void currentTick;
		const changedRun = key !== lastKey;
		lastKey = key;
		if (changedRun) {
			formError = '';
			notice = '';
			contextError = '';
			contextNotice = '';
		}
		void reload(engine, runId, changedRun);
	});

	function changeScope(value: string) {
		scope = value;
		formError = '';
		notice = '';
		fillInputs(accounting, value);
	}

	function errorMessage(error: unknown): string {
		if (error instanceof EngineError) {
			if (error.status === 404) return t('modelsErrorNotFound');
			if (error.status === 409) return t('modelsErrorNoProfile');
			if (error.status === 422) return t('modelsErrorInvalid');
		}
		return t('modelsErrorGeneric', {
			message: error instanceof Error ? error.message : String(error)
		});
	}

	async function submit(clear: boolean) {
		formError = '';
		notice = '';
		const callLimit = clear ? null : parseLimit(callInput);
		const tokenLimit = clear ? null : parseLimit(tokenInput);
		if (callLimit === undefined || tokenLimit === undefined) {
			formError = t('modelsErrorInvalid');
			return;
		}
		saving = true;
		const targetEngine = engine;
		const targetRun = runId;
		try {
			await setModelBudget(
				targetEngine,
				targetRun,
				scope === '' ? null : scope,
				callLimit,
				tokenLimit
			);
			notice =
				clear || (callLimit === null && tokenLimit === null)
					? t('modelsCleared')
					: t('modelsSaved');
			await reload(targetEngine, targetRun, true);
		} catch (error) {
			formError = errorMessage(error);
		} finally {
			saving = false;
		}
	}

	async function submitContext() {
		contextError = '';
		contextNotice = '';
		const limit = parseContextLimit(contextInput);
		if (limit === undefined) {
			contextError = t('modelsContextInvalid');
			return;
		}
		saving = true;
		const targetEngine = engine;
		const targetRun = runId;
		try {
			await setModelContext(targetEngine, targetRun, limit);
			contextNotice =
				limit === null ? t('modelsContextCleared') : t('modelsContextSaved', { limit });
			await reload(targetEngine, targetRun, false);
		} catch (error) {
			contextError = errorMessage(error);
		} finally {
			saving = false;
		}
	}

	function budgetText(used: number, limit: number | null, remaining: number | null): string {
		if (limit === null) return t('modelsBudgetUnlimited', { used });
		return t('modelsBudgetLimited', { used, limit, remaining: remaining ?? 0 });
	}

	function residentName(agentId: string): string {
		return names[agentId] ?? agentId;
	}
</script>

{#if evaluator}
	<section
		class="panel detail-card models-card"
		aria-labelledby="models-title"
		data-testid="model-panel"
	>
		<div class="panel-head">
			<div class="panel-title" id="models-title">{t('modelsTitle')}</div>
			{#if accounting}
				<div class="panel-meta">
					{t('modelsMeta', { tick: accounting.tick, revision: accounting.revision })}
				</div>
			{/if}
		</div>
		<p class="models-copy">{t('modelsNote')}</p>

		{#if loadError}
			<p class="models-error" role="alert" data-testid="model-load-error">
				{t('modelsLoadError', { message: loadError })}
			</p>
		{:else if !accounting}
			<p class="empty-inline">{t('modelsLoading')}</p>
		{:else}
			<div class="models-grid">
				<article class="models-box" data-testid="model-run-budget">
					<header class="box-head">
						<h3>{t('modelsRunBudget')}</h3>
						{#if accounting.budget.exhausted}
							<span class="status-chip warn" data-testid="model-run-exhausted">
								{t('modelsExhausted')}
							</span>
						{/if}
					</header>
					<div class="models-row">
						<span>{t('modelsCalls')}</span>
						<code data-testid="model-run-calls">
							{budgetText(
								accounting.budget.calls_used,
								accounting.budget.call_limit,
								accounting.budget.calls_remaining
							)}
						</code>
					</div>
					<div class="models-row">
						<span>{t('modelsTokens')}</span>
						<code data-testid="model-run-tokens">
							{budgetText(
								accounting.budget.tokens_used,
								accounting.budget.token_limit,
								accounting.budget.tokens_remaining
							)}
						</code>
					</div>
					<div class="models-row">
						<span>{t('modelsTotal')}</span>
						<code data-testid="model-total">
							{t('modelsUsageLine', {
								calls: accounting.total.calls,
								input: accounting.total.input_tokens,
								output: accounting.total.output_tokens
							})}
						</code>
					</div>
					{#if accounting.total.cost_micros !== null}
						<div class="models-row">
							<span>{t('modelsCost')}</span>
							<code>{accounting.total.cost_micros}</code>
						</div>
					{/if}
				</article>

				<form
					class="models-box models-form"
					data-testid="model-limit-form"
					onsubmit={(event) => {
						event.preventDefault();
						void submit(false);
					}}
				>
					<header class="box-head"><h3>{t('modelsSetLimits')}</h3></header>
					<label class="field">
						<span class="mini-label">{t('modelsScope')}</span>
						<select
							data-testid="model-scope"
							value={scope}
							onchange={(event) => changeScope(event.currentTarget.value)}
						>
							<option value="">{t('modelsScopeRun')}</option>
							{#each profiled as agentId (agentId)}
								<option value={agentId}>{residentName(agentId)}</option>
							{/each}
						</select>
					</label>
					<div class="field-pair">
						<label class="field">
							<span class="mini-label">{t('modelsCallLimit')}</span>
							<input
								data-testid="model-call-limit"
								type="text"
								inputmode="numeric"
								autocomplete="off"
								placeholder={t('modelsNoLimit')}
								bind:value={callInput}
							/>
						</label>
						<label class="field">
							<span class="mini-label">{t('modelsTokenLimit')}</span>
							<input
								data-testid="model-token-limit"
								type="text"
								inputmode="numeric"
								autocomplete="off"
								placeholder={t('modelsNoLimit')}
								bind:value={tokenInput}
							/>
						</label>
					</div>
					<p class="models-copy">{t('modelsLimitHint')}</p>
					<div class="form-actions">
						<button
							type="button"
							class="ghost-btn"
							data-testid="model-clear"
							disabled={saving}
							onclick={() => void submit(true)}
						>
							{t('modelsClear')}
						</button>
						<button type="submit" class="primary-btn" data-testid="model-save" disabled={saving}>
							{t('modelsSave')}
						</button>
					</div>
					{#if formError}
						<p class="models-error" role="alert" data-testid="model-error">{formError}</p>
					{:else if notice}
						<p class="models-notice" role="status" data-testid="model-notice">{notice}</p>
					{/if}
				</form>

				<form
					class="models-box models-form"
					data-testid="model-context-form"
					onsubmit={(event) => {
						event.preventDefault();
						void submitContext();
					}}
				>
					<header class="box-head"><h3>{t('modelsContextTitle')}</h3></header>
					<label class="field">
						<span class="mini-label">{t('modelsContextLimit')}</span>
						<input
							data-testid="model-context-limit"
							type="text"
							inputmode="numeric"
							autocomplete="off"
							placeholder={t('modelsNoLimit')}
							bind:value={contextInput}
						/>
					</label>
					<p class="models-copy">{t('modelsContextHint')}</p>
					<div class="form-actions">
						<button
							type="submit"
							class="primary-btn"
							data-testid="model-context-save"
							disabled={saving}
						>
							{t('modelsContextSave')}
						</button>
					</div>
					{#if contextError}
						<p class="models-error" role="alert" data-testid="model-context-error">
							{contextError}
						</p>
					{:else if contextNotice}
						<p class="models-notice" role="status" data-testid="model-context-notice">
							{contextNotice}
						</p>
					{/if}
				</form>
			</div>

			<div class="mini-label residents-label">{t('modelsResidents')}</div>
			<div class="resident-list">
				{#each accounting.agents as agent (agent.agent_id)}
					<article class="resident-row" data-testid={`model-resident-${agent.agent_id}`}>
						<header class="box-head">
							<h3>{residentName(agent.agent_id)} <code>{agent.agent_id}</code></h3>
							{#if agent.budget.exhausted}
								<span class="status-chip warn">{t('modelsExhausted')}</span>
							{/if}
						</header>
						<div class="models-row">
							<span>{t('modelsPolicy')}</span>
							{#if agent.profile}
								<code data-testid={`model-policy-${agent.agent_id}`}>
									{agent.profile.provider} · {agent.profile.model} · {agent.profile.mode}
								</code>
							{:else}
								<code data-testid={`model-policy-${agent.agent_id}`}>
									{t('modelsOfflineDefault')}
								</code>
							{/if}
						</div>
						{#if agent.profile}
							<div class="models-detail">
								{t('modelsPolicyDetail', {
									cassette: agent.profile.cassette_id ?? t('modelsNoCassette'),
									tick: agent.profile.updated_tick
								})}
							</div>
						{/if}
						<div class="models-row">
							<span>{t('modelsUsage')}</span>
							<code data-testid={`model-usage-${agent.agent_id}`}>
								{t('modelsUsageLine', {
									calls: agent.calls,
									input: agent.input_tokens,
									output: agent.output_tokens
								})}
							</code>
						</div>
						{#if agent.cost_micros !== null}
							<div class="models-row">
								<span>{t('modelsCost')}</span>
								<code>{agent.cost_micros}</code>
							</div>
						{/if}
						{#if agent.profile}
							<div class="models-row">
								<span>{t('modelsCalls')}</span>
								<code data-testid={`model-calls-${agent.agent_id}`}>
									{budgetText(
										agent.budget.calls_used,
										agent.budget.call_limit,
										agent.budget.calls_remaining
									)}
								</code>
							</div>
							<div class="models-row">
								<span>{t('modelsTokens')}</span>
								<code data-testid={`model-tokens-${agent.agent_id}`}>
									{budgetText(
										agent.budget.tokens_used,
										agent.budget.token_limit,
										agent.budget.tokens_remaining
									)}
								</code>
							</div>
						{/if}
					</article>
				{:else}
					<p class="empty-inline">{t('modelsNoResidents')}</p>
				{/each}
			</div>
		{/if}
	</section>
{/if}

<style>
	/* Same frame as the Lab's other detail cards (their styles are page-scoped). */
	.models-card {
		flex: none;
		display: flex;
		flex-direction: column;
		min-width: 0;
		padding: 16px 20px 17px;
		background: var(--panel);
		border: 1px solid var(--border);
		border-radius: var(--radius-panel);
	}

	.panel-head {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 12px;
		margin-bottom: 8px;
	}

	.panel-title {
		font: 600 14px/1.2 var(--font-ui);
		letter-spacing: -0.01em;
	}

	.panel-meta {
		font: 500 11px/1 var(--font-mono);
		color: var(--faint);
	}

	.models-copy {
		margin: 0;
		font: 500 12px/1.45 var(--font-ui);
		color: var(--muted);
	}

	.models-grid {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
		gap: 12px;
		margin-top: 10px;
	}

	.models-box,
	.resident-row {
		display: flex;
		flex-direction: column;
		gap: 6px;
		min-width: 0;
		padding: 12px;
		border: 1px solid var(--border);
		border-radius: 10px;
		background: var(--panel-2);
	}

	.box-head {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 8px;
	}

	.box-head h3 {
		margin: 0;
		font: 600 14px/1.2 var(--font-ui);
		color: var(--text);
		overflow-wrap: anywhere;
	}

	.box-head h3 code {
		font: 500 11px/1 var(--font-mono);
		color: var(--faint);
	}

	.status-chip {
		flex: none;
		padding: 3px 8px;
		border: 1px solid var(--border);
		border-radius: 999px;
		font: 600 10px/1.2 var(--font-mono);
		letter-spacing: 0.06em;
		text-transform: uppercase;
		color: var(--muted);
	}

	.status-chip.warn {
		border-color: var(--warm);
		color: var(--text);
	}

	.mini-label {
		font: 600 10.5px/1.2 var(--font-mono);
		letter-spacing: 0.11em;
		text-transform: uppercase;
		color: var(--faint);
	}

	.residents-label {
		margin: 14px 0 6px;
	}

	.empty-inline {
		margin: 0;
		font: 500 12px/1.4 var(--font-ui);
		color: var(--muted);
	}

	.models-row {
		display: grid;
		/* The label keeps its width; long values wrap instead of covering it. */
		grid-template-columns: auto minmax(0, 1fr);
		align-items: center;
		gap: 2px 10px;
		font: 500 12px/1.35 var(--font-ui);
		color: var(--muted);
	}

	.models-row code {
		font: 600 11px/1.3 var(--font-mono);
		color: var(--text);
		text-align: right;
		overflow-wrap: anywhere;
	}

	.models-detail {
		font: 500 10.5px/1.3 var(--font-mono);
		color: var(--faint);
		overflow-wrap: anywhere;
	}

	.resident-list {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
		gap: 10px;
	}

	.field {
		display: flex;
		flex-direction: column;
		gap: 5px;
		min-width: 0;
	}

	.field-pair {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 10px;
	}

	.field select,
	.field input {
		height: 34px;
		min-width: 0;
		padding: 0 10px;
		border: 1px solid var(--border-2);
		border-radius: 8px;
		background: var(--panel);
		color: var(--text);
		font: 500 12px var(--font-mono);
	}

	.form-actions {
		display: flex;
		justify-content: flex-end;
		gap: 8px;
		margin-top: 4px;
	}

	.ghost-btn,
	.primary-btn {
		height: 34px;
		padding: 0 12px;
		border-radius: 8px;
		font: 600 12px var(--font-ui);
		white-space: nowrap;
	}

	.ghost-btn {
		border: 1px solid var(--border-2);
		background: transparent;
		color: var(--text);
	}

	.ghost-btn:hover:not(:disabled) {
		background: var(--panel-2);
	}

	.primary-btn {
		border: none;
		background: var(--accent);
		color: var(--accent-ink);
	}

	.ghost-btn:disabled,
	.primary-btn:disabled {
		opacity: 0.6;
		cursor: progress;
	}

	.models-error {
		margin: 6px 0 0;
		font: 500 12px/1.4 var(--font-ui);
		color: var(--warm);
	}

	.models-notice {
		margin: 6px 0 0;
		font: 500 12px/1.4 var(--font-ui);
		color: var(--success);
	}

	@media (max-width: 920px) {
		.models-card {
			padding: 14px;
		}

		.panel-head {
			flex-wrap: wrap;
			gap: 6px;
		}

		.field-pair {
			grid-template-columns: 1fr;
		}
	}
</style>
