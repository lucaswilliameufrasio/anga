<script lang="ts">
	import { onMount } from 'svelte';
	import { resolve } from '$app/paths';
	import { replaceState } from '$app/navigation';
	import { page } from '$app/state';
	import { localeFromUrl, translate, type MessageKey } from '#lib/i18n';
	import { auth } from '#lib/auth.svelte';
	import { SCENARIOS, SCENARIO_IDS, scenarioSpec } from '#lib/data/scenarios';
	import { createLivePair, engineLabel, ensureDemoRuns } from '#lib/engine/client';
	import type { CheckpointResponse, RunView } from '#lib/engine/types';
	import {
		LAST_PAIR_KEY,
		SIDES,
		advanceSide,
		applyOutcomes,
		deriveSync,
		firstDivergentTick,
		imbalance,
		loadPending,
		mergeOwnership,
		newPending,
		pairKey,
		planStep,
		replyRecords,
		savePending,
		stepFinished,
		type AdvanceReceipt,
		type AdvanceView,
		type OwnershipView,
		type PairRef,
		type PairTransport,
		type PendingStep,
		type Side,
		type TimingsView,
		type TransportResult
	} from '#lib/engine/paired';
	import AuthChip from '#lib/components/AuthChip.svelte';
	import BrandMark from '#lib/components/BrandMark.svelte';
	import PairImbalance from '#lib/components/PairImbalance.svelte';
	import PairOwnership from '#lib/components/PairOwnership.svelte';

	const DEMO_PAIR: PairRef = { python: 'fd-receipt-py', rust: 'fd-receipt-rs' };
	const CONTROLLER = 'lab-operator';
	const RUN_ID = /^[\x21-\x7e]{1,128}$/;

	const locale = $derived(localeFromUrl(page.url));
	const t = (key: MessageKey, vars?: Record<string, string | number>) =>
		translate(locale, key, vars);

	let ref = $state<PairRef>(DEMO_PAIR);
	let states = $state<Record<Side, RunView | null>>({ python: null, rust: null });
	let missing = $state<Record<Side, boolean>>({ python: false, rust: false });
	let digests = $state<Record<Side, Array<string | null>>>({ python: [], rust: [] });
	let snapshots = $state<Record<Side, CheckpointResponse | null>>({ python: null, rust: null });
	let ownership = $state<Record<Side, OwnershipView | null>>({ python: null, rust: null });
	let timings = $state<Record<Side, TimingsView | null>>({ python: null, rust: null });
	let receipts = $state<Record<Side, { receipt: AdvanceReceipt; replayed: boolean } | null>>({
		python: null,
		rust: null
	});
	let failures = $state<Partial<Record<Side, string>>>({});
	let busy = $state<'stepping' | 'recovering' | null>(null);
	let running = $state(false);
	let notice = $state<string | null>(null);
	let loadError = $state<string | null>(null);
	let ownershipBusy = $state<string | null>(null);
	let ownershipError = $state<string | null>(null);
	let creating = $state(false);
	let createError = $state<string | null>(null);
	let newScenario = $state('forgotten-debt');
	let newBranch = $state(SCENARIOS['forgotten-debt'].defaultBranch);
	let mounted = $state(false);

	const participant = $derived(auth.mode === 'oidc' && auth.membership?.role === 'participant');
	const ticks = $derived(
		states.python && states.rust
			? { python: states.python.current_tick, rust: states.rust.current_tick }
			: null
	);
	const lastTick = $derived(states.python?.last_tick ?? states.rust?.last_tick ?? 0);
	const pairTick = $derived(ticks ? Math.min(ticks.python, ticks.rust) : 0);
	const divergentTick = $derived(firstDivergentTick(digests.python, digests.rust));
	const sync = $derived(deriveSync(ticks, lastTick, failures, divergentTick, busy));
	const scenario = $derived(scenarioSpec(states.python?.scenario ?? states.rust?.scenario));
	const names = $derived(
		Object.fromEntries(scenario.agents.map((agent) => [agent.id, agent.name])) as Record<
			string,
			string
		>
	);
	const rows = $derived(mergeOwnership(ownership.python, ownership.rust));
	const replies = $derived(replyRecords(snapshots.python?.snapshot.events ?? []));
	const balance = $derived(imbalance(timings.python, timings.rust));
	const canStep = $derived(
		!participant &&
			busy === null &&
			ticks !== null &&
			divergentTick === null &&
			(sync.kind === 'synced' || sync.kind === 'lagging' || sync.kind === 'failed')
	);
	const resumeSide = $derived(
		sync.kind === 'lagging' || sync.kind === 'failed' ? (sync.side as Side) : null
	);
	const engineCards = $derived(
		SIDES.map((side) => ({
			side,
			run: states[side],
			digest: digests[side][pairTick] ?? null,
			other: digests[side === 'python' ? 'rust' : 'python'][pairTick] ?? null
		}))
	);
	const completed = $derived(states.python?.completed === true && states.rust?.completed === true);
	const syncText = $derived.by(() => {
		const engine = sync.side ? engineLabel(sync.side) : '';
		switch (sync.kind) {
			case 'synced':
				return t('syncSynced', { tick: sync.tick ?? 0 });
			case 'stepping':
				return t('syncStepping');
			case 'recovering':
				return t('syncRecovering');
			case 'lagging':
				return t('syncLagging', { engine, tick: sync.tick ?? 0 });
			case 'failed':
				return t('syncFailed', { engine, message: failures[sync.side as Side] ?? '' });
			case 'diverged':
				return t('syncDiverged', { tick: sync.tick ?? 0 });
			case 'complete':
				return t('syncComplete', { tick: sync.tick ?? 0 });
			default:
				return t('syncIdle');
		}
	});
	const labHref = $derived(resolve((locale === 'en' ? '/lab?lang=en' : '/lab') as '/lab'));
	const languageHref = $derived(
		resolve(
			`/lab/paired?${new URLSearchParams({
				py: ref.python,
				rs: ref.rust,
				...(locale === 'en' ? {} : { lang: 'en' })
			}).toString()}` as '/lab/paired'
		)
	);

	function storage(): Storage | null {
		try {
			return window.localStorage;
		} catch {
			return null;
		}
	}

	async function bff<T>(side: Side, path: string, body: Record<string, unknown>) {
		let response: Response;
		try {
			response = await fetch(`/api/engine/${side}/${path}`, {
				method: 'POST',
				headers: { 'content-type': 'application/json' },
				body: JSON.stringify(body)
			});
		} catch {
			return { ok: false, status: 0, body: null, message: 'network error' } as TransportResult<T>;
		}
		const text = await response.text().catch(() => '');
		if (!response.ok) {
			return {
				ok: false,
				status: response.status,
				body: null,
				message: `HTTP ${response.status}`
			} as TransportResult<T>;
		}
		try {
			return { ok: true, status: response.status, body: JSON.parse(text) as T, message: '' };
		} catch {
			return { ok: false, status: 502, body: null, message: 'invalid JSON' } as TransportResult<T>;
		}
	}

	const transport: PairTransport = {
		advance: (side, runId, body) =>
			bff<AdvanceView>(side, `runs/${encodeURIComponent(runId)}/advance`, body),
		state: (side, runId) =>
			bff<AdvanceView>(side, `runs/${encodeURIComponent(runId)}/state`, {
				version: 1,
				run_id: runId
			})
	};

	function runBody(runId: string, extra: Record<string, unknown> = {}) {
		return { version: 1, run_id: runId, ...extra };
	}

	async function loadSide(side: Side) {
		const runId = ref[side];
		const path = `runs/${encodeURIComponent(runId)}`;
		const state = await bff<RunView>(side, `${path}/state`, runBody(runId));
		if (!state.ok || !state.body) {
			missing[side] = state.status === 404;
			states[side] = null;
			if (state.status !== 404) throw new Error(`${engineLabel(side)}: ${state.message}`);
			return;
		}
		missing[side] = false;
		const [own, time] = await Promise.all([
			bff<OwnershipView>(side, `${path}/ownership`, runBody(runId)),
			bff<TimingsView>(side, `${path}/timings`, runBody(runId))
		]);
		ownership[side] = own.ok ? own.body : null;
		timings[side] = time.ok ? time.body : null;
		const known = digests[side];
		const next = known.slice(0, state.body.current_tick + 1);
		const wanted: number[] = [];
		for (let tick = 0; tick <= state.body.current_tick; tick += 1) {
			if (!next[tick]) wanted.push(tick);
		}
		const fetched = await Promise.all(
			wanted.map((tick) =>
				bff<CheckpointResponse>(side, `${path}/checkpoints/query`, runBody(runId, { tick }))
			)
		);
		wanted.forEach((tick, index) => {
			next[tick] = fetched[index].ok ? (fetched[index].body?.state_digest ?? null) : null;
		});
		// Publish the run together with its digests so the view never shows a half-loaded tick.
		digests[side] = next;
		states[side] = state.body;
	}

	async function loadReplies() {
		if (!ticks) return;
		const runId = ref.python;
		const checkpoint = await bff<CheckpointResponse>(
			'python',
			`runs/${encodeURIComponent(runId)}/checkpoints/query`,
			runBody(runId, { tick: pairTick })
		);
		snapshots.python = checkpoint.ok ? checkpoint.body : null;
	}

	async function refresh() {
		loadError = null;
		try {
			await Promise.all(SIDES.map((side) => loadSide(side)));
			await loadReplies();
		} catch (error) {
			loadError = error instanceof Error ? error.message : String(error);
		}
	}

	async function step(): Promise<boolean> {
		if (busy || !ticks || participant) return false;
		const key = pairKey(ref);
		const store = storage();
		let pending: PendingStep | null = store ? loadPending(store, key) : null;
		const plan = planStep(ticks, lastTick, pending);
		if (!plan) return false;
		busy = pending ? 'recovering' : 'stepping';
		notice = null;
		const recovering = pending !== null;
		pending = pending ?? newPending(key, plan);
		if (store) savePending(store, pending, key);
		try {
			const before = { ...ticks };
			const outcomes = await Promise.all(
				plan.sides.map((side) => advanceSide(transport, side, ref[side], plan.target, before[side]))
			);
			const nextFailures: Partial<Record<Side, string>> = {};
			for (const outcome of outcomes) {
				if (outcome.kind === 'done' && outcome.receipt) {
					receipts[outcome.side] = { receipt: outcome.receipt, replayed: outcome.replayed };
				} else if (outcome.kind === 'failed') {
					nextFailures[outcome.side] = outcome.message || `HTTP ${outcome.status}`;
				}
			}
			failures = nextFailures;
			pending = applyOutcomes(pending, outcomes);
			if (store) savePending(store, pending, key);
			if (stepFinished(pending) && recovering) {
				notice = t('pairRecovered', { tick: plan.target });
			}
			return stepFinished(pending) && outcomes.every((outcome) => outcome.kind === 'done');
		} finally {
			busy = null;
			await refresh();
		}
	}

	async function runToEnd() {
		if (running) return;
		running = true;
		try {
			while (running && (await step())) {
				if (sync.kind !== 'synced') break;
			}
		} finally {
			running = false;
		}
	}

	async function setSlot(agentId: string, action: 'claim' | 'release') {
		if (ownershipBusy) return;
		ownershipBusy = agentId;
		ownershipError = null;
		try {
			const results = await Promise.all(
				SIDES.map((side) =>
					bff(side, `runs/${encodeURIComponent(ref[side])}/slots/${action}`, {
						version: 1,
						run_id: ref[side],
						agent_id: agentId,
						controller: CONTROLLER
					})
				)
			);
			const failed = results.find((result) => !result.ok);
			if (failed) ownershipError = t('ownershipError', { message: failed.message });
		} finally {
			ownershipBusy = null;
			await refresh();
		}
	}

	async function createPair() {
		if (creating) return;
		creating = true;
		createError = null;
		try {
			const specs = await createLivePair(newScenario, newBranch);
			const python = specs.find((spec) => spec.engine === 'python');
			const rust = specs.find((spec) => spec.engine === 'rust');
			if (!python || !rust) throw new Error('pair');
			await selectPair({ python: python.runId, rust: rust.runId });
		} catch (error) {
			createError = t('pairCreateError', {
				message: error instanceof Error ? error.message : String(error)
			});
		} finally {
			creating = false;
		}
	}

	async function selectPair(next: PairRef) {
		ref = next;
		states = { python: null, rust: null };
		digests = { python: [], rust: [] };
		receipts = { python: null, rust: null };
		ownership = { python: null, rust: null };
		timings = { python: null, rust: null };
		snapshots = { python: null, rust: null };
		failures = {};
		notice = null;
		storage()?.setItem(LAST_PAIR_KEY, JSON.stringify(next));
		writeUrl();
		await refresh();
		// A step interrupted by a reload or disconnect resumes with its original requests.
		const store = storage();
		if (store && loadPending(store, pairKey(next))) await step();
	}

	function writeUrl() {
		const query = `py=${encodeURIComponent(ref.python)}&rs=${encodeURIComponent(ref.rust)}`;
		const href = `/lab/paired?${query}${locale === 'en' ? '&lang=en' : ''}`;
		replaceState(resolve(href as '/lab/paired'), {}).catch(() => {});
	}

	function initialPair(): PairRef {
		const py = page.url.searchParams.get('py');
		const rs = page.url.searchParams.get('rs');
		if (py && rs && RUN_ID.test(py) && RUN_ID.test(rs)) return { python: py, rust: rs };
		try {
			const saved = JSON.parse(storage()?.getItem(LAST_PAIR_KEY) ?? 'null') as PairRef | null;
			if (saved && RUN_ID.test(saved.python) && RUN_ID.test(saved.rust)) return saved;
		} catch {
			// fall through to the demo pair
		}
		return DEMO_PAIR;
	}

	function onScenarioChange(event: Event) {
		newScenario = (event.currentTarget as HTMLSelectElement).value;
		newBranch = scenarioSpec(newScenario).defaultBranch;
	}

	function shortDigest(digest: string | null | undefined): string {
		return digest ? `${digest.slice(0, 8)}…${digest.slice(-4)}` : '—';
	}

	onMount(() => {
		mounted = true;
		const first = initialPair();
		void (async () => {
			if (first.python === DEMO_PAIR.python && first.rust === DEMO_PAIR.rust && !participant) {
				await ensureDemoRuns().catch(() => {});
			}
			await selectPair(first);
		})();
		return () => {
			running = false;
		};
	});

	$effect(() => {
		if (typeof document !== 'undefined') {
			document.documentElement.lang = locale === 'en' ? 'en' : 'pt-BR';
		}
	});
</script>

<svelte:head>
	<title>{t('appTitlePaired')}</title>
	<meta name="description" content={t('pairIntro')} />
</svelte:head>

<div class="paired-root" data-theme="lab">
	<header class="topbar">
		<a class="brand" href={labHref} aria-label={t('pairBackToLab')}>
			<BrandMark />
			<span class="brand-name">Angá <b>Lab</b></span>
		</a>
		<nav class="crumbs" aria-label="breadcrumb">
			<a href={labHref}>{t('pairBackToLab')}</a><i>/</i><b>{t('pairCrumb')}</b>
		</nav>
		<div class="top-actions">
			<a class="ghost-btn" href={languageHref} aria-label={t('switchLang')}>{t('langButton')}</a>
			<AuthChip {locale} />
		</div>
	</header>

	<main class="content">
		{#if participant}
			<section class="card forbidden" role="alert">{t('pairForbidden')}</section>
		{:else}
			<section class="card intro">
				<div class="intro-text">
					<h1>{t('pairCrumb')}</h1>
					<p>{t('pairIntro')}</p>
				</div>
				<form
					class="new-pair"
					aria-label={t('pairNew')}
					onsubmit={(event) => {
						event.preventDefault();
						void createPair();
					}}
				>
					<label>
						<span>{t('pairScenario')}</span>
						<select value={newScenario} onchange={onScenarioChange} disabled={creating}>
							{#each SCENARIO_IDS as id (id)}
								<option value={id}>{t(SCENARIOS[id].nameKey)}</option>
							{/each}
						</select>
					</label>
					<label>
						<span>{t('pairBranch')}</span>
						<select bind:value={newBranch} disabled={creating}>
							{#each scenarioSpec(newScenario).branches as branch (branch)}
								<option value={branch}>{branch}</option>
							{/each}
						</select>
					</label>
					<button class="primary-btn" type="submit" disabled={creating || !mounted}>
						{creating ? t('pairCreating') : t('pairCreate')}
					</button>
				</form>
				{#if createError}<p class="error" role="alert">{createError}</p>{/if}
			</section>

			<section class="card sync" aria-label={t('pairControls')}>
				<div class="sync-tick">
					<span>{t('pairTickLabel')}</span>
					<b data-testid="pair-tick">{pairTick}</b>
					<em>/ {lastTick}</em>
				</div>
				<div
					class={`sync-chip ${sync.kind}`}
					role="status"
					data-testid="sync-state"
					data-sync={sync.kind}
				>
					<i aria-hidden="true"></i>{syncText}
				</div>
				<div class="sync-actions">
					{#if resumeSide}
						<button
							class="advance-btn warn"
							type="button"
							disabled={busy !== null}
							onclick={() => void step()}
						>
							{t('pairRetry', { engine: engineLabel(resumeSide) })}
						</button>
					{/if}
					<button
						class="advance-btn"
						type="button"
						disabled={!canStep || completed || sync.kind !== 'synced'}
						onclick={() => void step()}
					>
						{t('pairStep')}
					</button>
					{#if running}
						<button class="advance-btn" type="button" onclick={() => (running = false)}>
							{t('pairStop')}
						</button>
					{:else}
						<button
							class="advance-btn"
							type="button"
							disabled={!canStep || completed || sync.kind !== 'synced'}
							onclick={() => void runToEnd()}
						>
							{t('pairToEnd')}
						</button>
					{/if}
					<button
						class="ghost-btn"
						type="button"
						disabled={busy !== null}
						onclick={() => void refresh()}
					>
						{t('pairRefresh')}
					</button>
				</div>
				{#if notice}<p class="notice" role="status" data-testid="pair-notice">{notice}</p>{/if}
				{#if loadError}<p class="error" role="alert">{loadError}</p>{/if}
			</section>

			<div class="engines">
				{#each engineCards as { side, run, digest, other } (side)}
					<section class={`card engine ${side}`} data-engine={side} aria-label={engineLabel(side)}>
						<header>
							<i class="dot" aria-hidden="true"></i>
							<h2>{engineLabel(side)}</h2>
							<code title={ref[side]}>{ref[side]}</code>
						</header>
						{#if missing[side]}
							<p class="error">{t('pairMissing')}</p>
						{:else}
							<div class="engine-tick" data-testid={`tick-${side}`}>
								{t('pairTickOf', { tick: run?.current_tick ?? '—', last: run?.last_tick ?? '—' })}
							</div>
							<dl>
								<div>
									<dt>{t('pairDigestAt', { tick: pairTick })}</dt>
									<dd><code>{shortDigest(digest)}</code></dd>
								</div>
								<div>
									<dt>{t('pairParity')}</dt>
									<dd
										class={digest && other ? (digest === other ? 'ok' : 'bad') : ''}
										data-testid={`digest-${side}`}
									>
										{digest && other
											? digest === other
												? t('pairDigestMatch')
												: t('pairDigestMismatch')
											: '—'}
									</dd>
								</div>
							</dl>
							<p class="receipt" data-testid={`receipt-${side}`}>
								{#if receipts[side]}
									{t('pairReceipt', {
										id: receipts[side].receipt.request_id ?? '—',
										from: receipts[side].receipt.from_tick,
										to: receipts[side].receipt.until_tick
									})}
									{#if receipts[side].replayed}<em data-replayed="true">
											{t('pairReplayed')}
										</em>{/if}
								{:else}
									{t('pairNoReceipt')}
								{/if}
							</p>
							{#if failures[side]}<p class="error">{failures[side]}</p>{/if}
						{/if}
					</section>
				{/each}
			</div>

			<div class="panels">
				<PairOwnership
					{locale}
					{rows}
					{replies}
					{names}
					busyAgent={ownershipBusy}
					canClaim={!completed && pairTick > 0}
					error={ownershipError}
					onclaim={(agentId: string) => void setSlot(agentId, 'claim')}
					onrelease={(agentId: string) => void setSlot(agentId, 'release')}
				/>
				<PairImbalance {locale} data={balance} />
			</div>
		{/if}
	</main>
</div>

<style>
	.paired-root {
		min-height: 100dvh;
		background: var(--bg);
		color: var(--text);
		font-family: var(--font-ui);
	}

	.topbar {
		height: 60px;
		display: flex;
		align-items: center;
		gap: 18px;
		padding: 0 28px;
		border-bottom: 1px solid var(--border);
		background: var(--top);
	}

	.brand {
		display: flex;
		align-items: center;
		gap: 9px;
	}

	.brand-name {
		font: 500 15px var(--font-ui);
	}

	.crumbs {
		display: flex;
		align-items: center;
		gap: 8px;
		font-size: 13px;
		color: var(--muted);
		min-width: 0;
	}

	.crumbs a:hover {
		color: var(--text);
	}

	.crumbs i {
		font-style: normal;
		color: var(--faint);
	}

	.crumbs b {
		color: var(--text);
		font-weight: 600;
		white-space: nowrap;
	}

	.top-actions {
		margin-left: auto;
		display: flex;
		align-items: center;
		gap: 10px;
	}

	.content {
		max-width: 1280px;
		margin: 0 auto;
		padding: 24px 28px 40px;
		display: grid;
		gap: 16px;
	}

	.card {
		background: var(--panel);
		border: 1px solid var(--border);
		border-radius: var(--radius-panel);
		padding: 18px 20px;
		min-width: 0;
	}

	.intro {
		display: flex;
		flex-wrap: wrap;
		align-items: flex-end;
		justify-content: space-between;
		gap: 16px;
	}

	.intro h1 {
		margin: 0;
		font: 600 20px/1.2 var(--font-ui);
		letter-spacing: -0.01em;
	}

	.intro p {
		margin: 6px 0 0;
		color: var(--muted);
		font-size: 13px;
		max-width: 560px;
	}

	.new-pair {
		display: flex;
		flex-wrap: wrap;
		align-items: flex-end;
		gap: 10px;
	}

	.new-pair label {
		display: grid;
		gap: 4px;
		font: 500 10.5px var(--font-mono);
		text-transform: uppercase;
		letter-spacing: 0.08em;
		color: var(--faint);
	}

	select {
		height: 34px;
		padding: 0 10px;
		border-radius: 8px;
		border: 1px solid var(--border-2);
		background: var(--panel-2);
		color: var(--text);
		font: 500 12.5px var(--font-ui);
		text-transform: none;
		letter-spacing: 0;
	}

	.primary-btn {
		height: 34px;
		padding: 0 14px;
		border: none;
		border-radius: 8px;
		background: var(--accent);
		color: var(--accent-ink);
		font: 600 12px var(--font-ui);
	}

	.ghost-btn {
		height: 34px;
		padding: 0 12px;
		border: 1px solid var(--border-2);
		border-radius: 8px;
		background: transparent;
		color: var(--text);
		font: 600 12px var(--font-ui);
		display: inline-flex;
		align-items: center;
		white-space: nowrap;
	}

	.advance-btn {
		height: 34px;
		padding: 0 12px;
		border-radius: 8px;
		border: 1px solid color-mix(in srgb, var(--accent) 45%, var(--border));
		background: var(--accent-soft);
		color: var(--text);
		font: 600 12px var(--font-ui);
		white-space: nowrap;
	}

	.advance-btn.warn {
		border-color: color-mix(in srgb, var(--warm) 60%, var(--border));
		background: color-mix(in srgb, var(--warm) 14%, transparent);
	}

	.advance-btn:hover:not(:disabled),
	.ghost-btn:hover:not(:disabled) {
		background: var(--panel-2);
	}

	button:disabled {
		opacity: 0.45;
		cursor: not-allowed;
	}

	.sync {
		display: grid;
		grid-template-columns: auto minmax(0, 1fr) auto;
		align-items: center;
		gap: 12px 20px;
	}

	.sync-tick {
		display: flex;
		align-items: baseline;
		gap: 8px;
	}

	.sync-tick span {
		font: 600 10.5px var(--font-mono);
		text-transform: uppercase;
		letter-spacing: 0.1em;
		color: var(--faint);
	}

	.sync-tick b {
		font: 600 30px var(--font-mono);
	}

	.sync-tick em {
		font: 500 14px var(--font-mono);
		font-style: normal;
		color: var(--muted);
	}

	.sync-chip {
		justify-self: start;
		display: inline-flex;
		align-items: center;
		gap: 8px;
		min-height: 30px;
		padding: 4px 12px;
		border-radius: var(--radius-pill);
		border: 1px solid var(--border-2);
		font: 500 12px var(--font-mono);
	}

	.sync-chip i {
		width: 8px;
		height: 8px;
		flex: none;
		border-radius: 50%;
		background: var(--faint);
	}

	.sync-chip.synced,
	.sync-chip.complete {
		border-color: var(--success-border);
		background: var(--success-bg);
	}

	.sync-chip.synced i,
	.sync-chip.complete i {
		background: var(--success);
	}

	.sync-chip.stepping i,
	.sync-chip.recovering i {
		background: var(--cyan);
	}

	.sync-chip.lagging,
	.sync-chip.failed,
	.sync-chip.diverged {
		border-color: color-mix(in srgb, var(--warm) 55%, transparent);
		background: color-mix(in srgb, var(--warm) 12%, transparent);
	}

	.sync-chip.lagging i,
	.sync-chip.failed i,
	.sync-chip.diverged i {
		background: var(--warm);
	}

	.sync-actions {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
		justify-content: flex-end;
	}

	.notice,
	.error {
		grid-column: 1 / -1;
		margin: 0;
		font-size: 12.5px;
	}

	.notice {
		color: var(--success);
	}

	.error {
		color: var(--warm);
	}

	.engines,
	.panels {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		gap: 16px;
	}

	.panels {
		grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr);
		align-items: start;
	}

	.engine {
		border-top: 3px solid var(--py);
	}

	.engine.rust {
		border-top-color: var(--rust);
	}

	.engine header {
		display: flex;
		align-items: center;
		gap: 9px;
		min-width: 0;
	}

	.engine h2 {
		margin: 0;
		font: 600 15px var(--font-ui);
	}

	.engine .dot {
		width: 10px;
		height: 10px;
		border-radius: 50%;
		background: var(--py);
	}

	.engine.rust .dot {
		background: var(--rust);
	}

	.engine code {
		font: 400 11.5px var(--font-mono);
		color: var(--faint);
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		min-width: 0;
	}

	.engine header code {
		margin-left: auto;
	}

	.engine-tick {
		margin: 14px 0 10px;
		font: 600 22px var(--font-mono);
	}

	.engine dl {
		margin: 0;
		display: grid;
		gap: 6px;
	}

	.engine dl div {
		display: flex;
		justify-content: space-between;
		gap: 10px;
		font-size: 12.5px;
	}

	.engine dt {
		color: var(--muted);
	}

	.engine dd {
		margin: 0;
		font: 500 12px var(--font-mono);
	}

	.engine dd code {
		color: var(--text);
	}

	.engine dd.ok {
		color: var(--success);
	}

	.engine dd.bad {
		color: var(--warm);
	}

	.receipt {
		margin: 12px 0 0;
		padding-top: 10px;
		border-top: 1px solid var(--border);
		font: 400 11.5px/1.6 var(--font-mono);
		color: var(--muted);
		display: grid;
		gap: 2px;
	}

	.receipt em {
		font-style: normal;
		color: var(--cyan);
	}

	.forbidden {
		color: var(--warm);
	}

	@media (max-width: 900px) {
		.panels {
			grid-template-columns: minmax(0, 1fr);
		}

		.sync {
			grid-template-columns: minmax(0, 1fr);
		}

		.sync-actions {
			justify-content: flex-start;
		}
	}

	@media (max-width: 640px) {
		.topbar {
			padding: 0 14px;
			gap: 10px;
		}

		.brand-name,
		.crumbs a,
		.crumbs i {
			display: none;
		}

		.content {
			padding: 16px 12px 32px;
			gap: 12px;
		}

		.card {
			padding: 16px 14px;
		}

		.engines {
			grid-template-columns: minmax(0, 1fr);
			gap: 12px;
		}

		.new-pair {
			width: 100%;
		}

		.new-pair label {
			flex: 1 1 140px;
		}

		select {
			width: 100%;
		}
	}
</style>
