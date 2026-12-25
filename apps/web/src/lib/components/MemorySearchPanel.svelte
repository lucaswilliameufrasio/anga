<script lang="ts">
	import { auth } from '#lib/auth.svelte';
	import { provenanceKey } from '#lib/data/jandaia';
	import type { MessageKey } from '#lib/i18n';
	import { EngineError } from '#lib/engine/client';
	import {
		LEXICAL_MODEL,
		MAX_QUERY,
		loadEmbeddingModel,
		searchMemories,
		type RetrieveResponse
	} from '#lib/engine/memories';
	import { MAX_RANKED, closestMemories } from '#lib/engine/memory-order.js';
	import type { EngineId, MemoryRow, Provenance } from '#lib/engine/types';

	interface Props {
		engine: EngineId;
		runId: string;
		agentId: string;
		agentName: string;
		tick: number;
		ticksPerDay: number;
		t: (key: MessageKey, vars?: Record<string, string | number>) => string;
	}

	let { engine, runId, agentId, agentName, tick, ticksPerDay, t }: Props = $props();

	// The proxy denies retrieval to participants, who must not read other minds.
	const evaluator = $derived(
		auth.loaded && !(auth.mode === 'oidc' && auth.membership?.role === 'participant')
	);

	let model = $state('');
	let query = $state('');
	let result = $state<RetrieveResponse | null>(null);
	let searched = $state('');
	let searching = $state(false);
	let error = $state('');
	let seq = 0;
	const closest = $derived(closestMemories(result?.memories ?? [], 5));

	$effect(() => {
		const target = [engine, runId] as const;
		model = '';
		if (!evaluator) return;
		let current = true;
		loadEmbeddingModel(...target).then(
			(value) => {
				if (current) model = value;
			},
			// The search itself reports a failing engine.
			() => {}
		);
		return () => {
			current = false;
		};
	});

	// Results belong to one run, resident and tick: drop them when any changes.
	$effect(() => {
		void [engine, runId, agentId, tick];
		seq += 1;
		result = null;
		error = '';
		searching = false;
	});

	/** The engines return 1 - distance/2, where unrelated texts already score 0.5. */
	function likeness(similarity: number): number {
		return Math.round(Math.max(0, 2 * similarity - 1) * 100);
	}

	function errorMessage(reason: unknown): string {
		if (reason instanceof EngineError) {
			if (reason.status === 422) return t('searchErrorWords');
			if (reason.status === 502) return t('searchErrorModel');
		}
		return t('searchErrorGeneric', {
			message: reason instanceof Error ? reason.message : String(reason)
		});
	}

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		const text = query.trim();
		if (!text || searching || tick < 1) return;
		const current = ++seq;
		searching = true;
		error = '';
		try {
			const found = await searchMemories(engine, runId, agentId, tick, ticksPerDay, text);
			if (current !== seq) return;
			result = found;
			model = found.embedding_model;
			searched = text;
		} catch (reason) {
			if (current !== seq) return;
			result = null;
			error = errorMessage(reason);
		} finally {
			if (current === seq) searching = false;
		}
	}
</script>

{#snippet memoryText(memory: MemoryRow)}
	<p>{memory.text}</p>
	<div class="search-meta">
		<code>{memory.memory_id}</code>
		<span>{t('tickChip', { tick: memory.created_tick })}</span>
		<span>{t(provenanceKey(memory.source as Provenance))}</span>
	</div>
{/snippet}

{#if evaluator}
	<section class="panel search-card" aria-labelledby="search-title" data-testid="memory-search">
		<div class="search-head">
			<h2 id="search-title">{t('searchTitle', { name: agentName })}</h2>
			{#if model}
				<span class="search-mode" data-testid="memory-search-mode" title={model}>
					{model === LEXICAL_MODEL ? t('searchByWords') : t('searchByMeaning')}
				</span>
			{/if}
		</div>
		<form class="search-form" onsubmit={submit}>
			<input
				type="search"
				aria-label={t('searchLabel', { name: agentName })}
				placeholder={t('searchPlaceholder')}
				maxlength={MAX_QUERY}
				autocomplete="off"
				disabled={tick < 1}
				bind:value={query}
			/>
			<button type="submit" disabled={searching || tick < 1 || !query.trim()}>
				{searching ? t('searching') : t('searchAction')}
			</button>
		</form>
		<div aria-live="polite">
			{#if tick < 1}
				<p class="search-copy">{t('searchTickZero')}</p>
			{:else if error}
				<p class="search-error" data-testid="memory-search-error">{error}</p>
			{:else if result}
				<p class="search-copy">{t('searchOrder', { query: searched, tick })}</p>
				{#if closest.length > 0}
					<ol data-testid="memory-search-results">
						{#each closest as memory (memory.memory_id)}
							<li>
								{@render memoryText(memory)}
								<div class="search-similarity">
									<span>{t('searchSimilarity')}</span>
									<i aria-hidden="true"><b style:width={`${likeness(memory.similarity)}%`}></b></i>
									<code>{likeness(memory.similarity)}%</code>
									<span>{t('searchRecall', { position: memory.recall })}</span>
								</div>
							</li>
						{/each}
					</ol>
				{:else}
					<p class="search-copy">{t('searchEmpty')}</p>
				{/if}
				{#if result.memories.length === MAX_RANKED}
					<p class="search-copy">{t('searchLimit', { count: MAX_RANKED })}</p>
				{/if}
				{#if result.pinned.length > 0}
					<h3>{t('searchPinned')}</h3>
					<ul data-testid="memory-search-pinned">
						{#each result.pinned as memory (memory.memory_id)}
							<li>{@render memoryText(memory)}</li>
						{/each}
					</ul>
				{/if}
			{:else}
				<p class="search-copy">{t('searchHint')}</p>
			{/if}
		</div>
	</section>
{/if}

<style>
	/* Same frame as the Lab's other detail cards (their styles are page-scoped). */
	.search-card {
		flex: none;
		display: flex;
		flex-direction: column;
		gap: 10px;
		min-width: 0;
		padding: 16px 20px 17px;
		background: var(--panel);
		border: 1px solid var(--border);
		border-radius: var(--radius-panel);
	}

	.search-head {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: 6px 12px;
	}

	h2 {
		margin: 0;
		font: 600 14px/1.2 var(--font-ui);
		letter-spacing: -0.01em;
	}

	h3 {
		margin: 14px 0 0;
		font: 600 12px/1.3 var(--font-ui);
		color: var(--muted);
	}

	.search-mode {
		padding: 4px 9px;
		border: 1px solid var(--border-2);
		border-radius: 999px;
		font: 600 11px/1.2 var(--font-ui);
		color: var(--text);
	}

	.search-form {
		display: flex;
		gap: 8px;
	}

	input {
		flex: 1;
		min-width: 0;
		height: 44px;
		padding: 0 12px;
		border: 1px solid var(--border-2);
		border-radius: 8px;
		background: var(--panel-2);
		color: var(--text);
		font: 500 14px var(--font-ui);
	}

	input::placeholder {
		color: var(--muted);
		opacity: 1;
	}

	button {
		height: 44px;
		padding: 0 16px;
		border: none;
		border-radius: 8px;
		background: var(--accent);
		color: var(--accent-ink);
		font: 600 13px var(--font-ui);
		white-space: nowrap;
	}

	button:disabled {
		opacity: 0.6;
	}

	.search-copy,
	.search-error {
		margin: 0;
		font: 500 12px/1.45 var(--font-ui);
		color: var(--muted);
		overflow-wrap: anywhere;
	}

	.search-error {
		color: var(--warm);
	}

	ol,
	ul {
		margin: 8px 0 0;
		padding: 0;
		list-style: none;
	}

	li {
		padding: 10px 0;
		border-top: 1px solid var(--border);
	}

	li p {
		margin: 0 0 6px;
		font: 500 14px/1.4 var(--font-ui);
		color: var(--text);
		overflow-wrap: anywhere;
	}

	.search-meta,
	.search-similarity {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 4px 12px;
		font: 500 11px/1.4 var(--font-ui);
		color: var(--muted);
	}

	.search-meta code,
	.search-similarity code {
		font: 500 11px/1.4 var(--font-mono);
		overflow-wrap: anywhere;
	}

	.search-similarity {
		margin-top: 4px;
	}

	.search-similarity i {
		flex: 0 1 140px;
		height: 5px;
		border-radius: 999px;
		background: var(--border);
		overflow: hidden;
	}

	.search-similarity b {
		display: block;
		height: 100%;
		background: var(--accent);
	}

	@media (max-width: 920px) {
		.search-card {
			padding: 14px;
		}
	}
</style>
