<script lang="ts">
	import { onMount } from 'svelte';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { localeFromUrl, translate, type MessageKey } from '#lib/i18n';
	import { RESIDENTS, isResidentId, residentById, type ResidentId } from '#lib/data/jandaia';
	import { auth } from '#lib/auth.svelte';
	import {
		DEFAULT_SPEC,
		EngineError,
		RUN_SPECS,
		engineLabel,
		findSpec,
		isEngineId,
		loadCheckpoints,
		loadRunState,
		subscribeStream,
		ensureDemoRuns,
		type StreamStatus
	} from '#lib/engine/client';
	import type { CheckpointResponse, EngineId, RunView } from '#lib/engine/types';
	import { buildResidentView } from '#lib/engine/view';
	import BrandMark from '#lib/components/BrandMark.svelte';
	import AuthChip from '#lib/components/AuthChip.svelte';
	import CityScene from '#lib/components/CityScene.svelte';
	import ParticipantComposer from '#lib/components/ParticipantComposer.svelte';
	import ParticipantSlot from '#lib/components/ParticipantSlot.svelte';
	import Inspector from '#lib/components/Inspector.svelte';
	import Timeline from '#lib/components/Timeline.svelte';

	const validIdPattern = /^[A-Za-z0-9._~-]{1,128}$/;

	function initialEngine(): EngineId {
		const candidate = page.url.searchParams.get('engine');
		return isEngineId(candidate) ? candidate : DEFAULT_SPEC.engine;
	}

	function initialRunId(engine: EngineId): string {
		const candidate = page.url.searchParams.get('run');
		if (candidate && validIdPattern.test(candidate)) return candidate;
		return RUN_SPECS.find((spec) => spec.engine === engine)?.runId ?? DEFAULT_SPEC.runId;
	}

	function initialTick(): number | null {
		const raw = page.url.searchParams.get('tick');
		if (raw === null) return null;
		const parsed = Number(raw);
		return Number.isInteger(parsed) && parsed >= 0 ? parsed : null;
	}

	const initialEngineId = initialEngine();
	let engine = $state<EngineId>(initialEngineId);
	let runId = $state<string>(initialRunId(initialEngineId));
	let tick = $state<number | null>(initialTick());
	let mode = $state<'replay' | 'live'>(
		page.url.searchParams.get('mode') === 'live' ? 'live' : 'replay'
	);
	let selectedId = $state<ResidentId>(
		isResidentId(page.url.searchParams.get('resident'))
			? (page.url.searchParams.get('resident') as ResidentId)
			: 'carlos'
	);
	let status = $state<'loading' | 'ready' | 'empty' | 'error'>('loading');
	let preparing = $state(false);
	let prepError = $state('');
	let engineError = $state<{ engine: EngineId; message: string } | null>(null);
	let runState = $state<RunView | null>(null);
	let checkpoints = $state<Array<CheckpointResponse | null>>([]);
	let wsStatus = $state<StreamStatus>('connecting');
	let mapArea = $state<HTMLDivElement>();
	let mapW = $state(1440);
	let mapH = $state(900);

	const locale = $derived(localeFromUrl(page.url));
	const t = (key: MessageKey, vars?: Record<string, string | number>) =>
		translate(locale, key, vars);

	const lockedResidentId = $derived(
		auth.mode === 'oidc' &&
			auth.membership?.role === 'participant' &&
			isResidentId(auth.membership.agentId)
			? auth.membership.agentId
			: null
	);
	const isParticipant = $derived(lockedResidentId !== null);
	const isNonSpatial = $derived(runState !== null && runState.scenario !== 'forgotten-debt');
	const effectiveSelectedId = $derived(lockedResidentId ?? selectedId);
	const selectedResident = $derived(residentById(effectiveSelectedId));
	const snapshot = $derived(tick !== null ? (checkpoints[tick]?.snapshot ?? null) : null);
	const currentSnapshot = $derived(
		runState ? (checkpoints[runState.current_tick]?.snapshot ?? snapshot) : snapshot
	);
	const view = $derived(snapshot ? buildResidentView(effectiveSelectedId, snapshot) : null);

	const markers = $derived(
		isNonSpatial
			? []
			: RESIDENTS.filter((resident) => !lockedResidentId || resident.id === lockedResidentId).map(
					(resident) => ({ ...resident, selected: resident.id === effectiveSelectedId })
				)
	);
	const otherResidents = $derived(
		RESIDENTS.filter((resident) => resident.id !== effectiveSelectedId).map((resident) => ({
			id: resident.id,
			name: resident.name
		}))
	);

	$effect(() => {
		if (lockedResidentId && selectedId !== lockedResidentId) {
			selectedId = lockedResidentId;
		}
	});

	const frame = $derived.by(() => {
		const scale = Math.max(mapW / 1440, mapH / 900);
		const width = 1440 * scale;
		const height = 900 * scale;
		return { left: (mapW - width) / 2, top: (mapH - height) / 2, width, height };
	});

	const wsLabel = $derived(
		t(
			wsStatus === 'connected'
				? 'wsConnected'
				: wsStatus === 'connecting'
					? 'wsConnecting'
					: wsStatus === 'reconnecting'
						? 'wsReconnecting'
						: 'wsDisconnected'
		)
	);

	function query(params: Array<[string, string | number | null | undefined]>): string {
		return params
			.filter((entry): entry is [string, string | number] => entry[1] !== null && entry[1] !== '')
			.map(([key, value]) => `${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`)
			.join('&');
	}

	const jandaiaHref = $derived(
		resolve(
			locale === 'en'
				? `/?${query([
						['engine', engine],
						['run', runId],
						['tick', tick],
						['resident', selectedId],
						['mode', mode === 'live' ? 'live' : null],
						['lang', 'en']
					])}`
				: `/?${query([
						['engine', engine],
						['run', runId],
						['tick', tick],
						['resident', selectedId],
						['mode', mode === 'live' ? 'live' : null]
					])}`
		)
	);

	const worldHref = $derived(resolve((locale === 'en' ? '/world?lang=en' : '/world') as '/world'));

	const labHref = $derived(
		resolve(
			locale === 'en'
				? `/lab?${query([
						['engine', engine],
						['run', runId],
						['tick', tick],
						['resident', selectedId],
						['mode', mode === 'live' ? 'live' : null],
						['lang', 'en']
					])}`
				: `/lab?${query([
						['engine', engine],
						['run', runId],
						['tick', tick],
						['resident', selectedId],
						['mode', mode === 'live' ? 'live' : null]
					])}`
		)
	);

	const languageHref = $derived(
		resolve(
			locale === 'en'
				? `/?${query([
						['engine', engine],
						['run', runId],
						['tick', tick],
						['resident', selectedId],
						['mode', mode === 'live' ? 'live' : null]
					])}`
				: `/?${query([
						['engine', engine],
						['run', runId],
						['tick', tick],
						['resident', selectedId],
						['mode', mode === 'live' ? 'live' : null],
						['lang', 'en']
					])}`
		)
	);

	async function load(silent = false) {
		if (!silent) status = 'loading';
		engineError = null;
		try {
			const state = await loadRunState(engine, runId);
			if (!state) {
				runState = null;
				checkpoints = [];
				status = 'empty';
				return;
			}
			const loaded = await loadCheckpoints(engine, runId, state.current_tick);
			runState = state;
			checkpoints = loaded;
			if (tick === null || tick > state.current_tick) {
				tick = state.current_tick;
			}
			status = 'ready';
		} catch (error) {
			if (error instanceof EngineError) {
				if (error.status === 403 && isParticipant) {
					runState = null;
					checkpoints = [];
					status = 'empty';
					return;
				}
				engineError = { engine: error.engine, message: error.message };
			} else {
				engineError = { engine, message: String(error) };
			}
			status = 'error';
		}
	}

	async function prepareDemo() {
		preparing = true;
		prepError = '';
		try {
			await ensureDemoRuns();
			if (!findSpec(engine, runId)) {
				const fallback = RUN_SPECS.find((spec) => spec.engine === engine);
				if (fallback) {
					runId = fallback.runId;
					tick = null;
				}
			}
			await load();
		} catch (error) {
			prepError = error instanceof EngineError ? error.message : String(error);
		} finally {
			preparing = false;
		}
	}

	function selectTick(next: number) {
		tick = next;
	}

	onMount(() => {
		void load();
	});

	$effect(() => {
		if (typeof document !== 'undefined') {
			document.documentElement.lang = locale === 'en' ? 'en' : 'pt-BR';
		}
	});

	$effect(() => {
		if (status !== 'ready' || mode !== 'live') return;
		wsStatus = 'connecting';
		const stop = subscribeStream(engine, runId, 0, {
			onStatus: (next) => {
				wsStatus = next;
			}
		});
		return stop;
	});

	function toggleMode() {
		mode = mode === 'live' ? 'replay' : 'live';
	}

	$effect(() => {
		if (!mapArea) return;
		const observer = new ResizeObserver((entries) => {
			const rect = entries[0]?.contentRect;
			if (!rect) return;
			mapW = rect.width;
			mapH = rect.height;
		});
		observer.observe(mapArea);
		return () => observer.disconnect();
	});
</script>

<svelte:head>
	<title>{t('appTitleJandaia')}</title>
	<meta
		name="description"
		content="Jandaia — acompanhe residentes, memórias e crenças na simulação social do Angá."
	/>
</svelte:head>

<div class="jandaia" data-theme="jandaia">
	<header class="topbar">
		<div class="brand glass">
			<BrandMark />
			<span class="wordmark">Angá</span>
			<span class="vrule" aria-hidden="true"></span>
			<div class="crumb">
				<b>{t('brandCrumb')}</b>
				<em>
					{t('runMeta', {
						branch: runState?.branch ?? findSpec(engine, runId)?.branch ?? 'receipt',
						engine: engineLabel(engine)
					})}
				</em>
			</div>
		</div>

		<div class="top-right">
			<nav class="switch glass" aria-label={t('workspaces')}>
				<a class="active" href={jandaiaHref} aria-current="page">{t('jandaia')}</a>
				{#if !isParticipant}
					<a href={worldHref}>{t('world')}</a>
					<a href={labHref}>{t('lab')}</a>
				{/if}
			</nav>
			<button
				class="status glass"
				type="button"
				title={mode === 'live' ? wsLabel : t('replay')}
				aria-label={mode === 'live' ? wsLabel : t('replay')}
				aria-pressed={mode === 'live'}
				onclick={toggleMode}
			>
				<i class={mode === 'live' && wsStatus === 'connected' ? 'on' : 'off'} aria-hidden="true"
				></i>
				{mode === 'live' ? t('liveMode') : t('replay')}
				<b>tick {tick ?? '—'}</b>
			</button>
			<a class="lang-btn glass" href={languageHref} aria-label={t('switchLang')}>
				{t('langButton')}
			</a>
			<AuthChip {locale} />
		</div>
	</header>

	<div class="map-area" bind:this={mapArea} role="region" aria-label={t('mapAria')}>
		<CityScene />
		{#if status === 'ready' && tick !== null && !isNonSpatial}
			<div
				class="scene-frame"
				style={`left:${frame.left}px;top:${frame.top}px;width:${frame.width}px;height:${frame.height}px`}
			>
				{#each markers as resident (resident.id)}
					{#if resident.selected}
						<span
							class="ring"
							aria-hidden="true"
							style={`left:${(resident.x / 480) * 100}%;top:${(resident.y / 300) * 100}%`}
						></span>
						<div
							class="char-tag"
							style={`left:${(resident.x / 480) * 100}%;top:${((resident.y - 21) / 300) * 100}%`}
						>
							<i aria-hidden="true"></i>
							{resident.name}
						</div>
					{/if}
					<button
						class={`hotspot${resident.selected ? ' selected' : ''}`}
						type="button"
						style={`left:${(resident.x / 480) * 100}%;top:${(resident.y / 300) * 100}%`}
						aria-label={t('selectResident', { name: resident.name })}
						aria-pressed={resident.selected}
						onclick={() => (selectedId = resident.id)}
					>
						<span class="visually-hidden">{resident.name}</span>
					</button>
				{/each}
			</div>
		{/if}

		<div class="place glass">
			<svg width="13" height="13" viewBox="0 0 14 14" fill="none" aria-hidden="true">
				<path
					d="M7 13s4.6-4.1 4.6-7.4A4.6 4.6 0 0 0 2.4 5.6C2.4 8.9 7 13 7 13Z"
					stroke="currentColor"
					stroke-width="1.5"
				/>
				<circle cx="7" cy="5.6" r="1.6" fill="currentColor" />
			</svg>
			{t('place')}
			<span>· {t('sector')}</span>
		</div>
	</div>

	{#if status === 'loading'}
		<div class="state-card glass" role="status" aria-live="polite">
			<span class="spinner" aria-hidden="true"></span>
			<p>{t('loadingRun')}</p>
		</div>
	{:else if status === 'error'}
		<div class="state-card glass" role="alert">
			<h2>{t('engineUnavailableTitle')}</h2>
			<p>{t('engineUnavailableBody', { engine: engineLabel(engineError?.engine ?? engine) })}</p>
			<button class="state-btn" type="button" onclick={() => void load()}>
				{t('retry')}
			</button>
		</div>
	{:else if status === 'empty'}
		<div class="state-card glass" role="status">
			<h2>{t('noRunTitle')}</h2>
			{#if isParticipant}
				<p>{t('participantNoRuns')}</p>
			{:else}
				<p>{t('noRunBody')}</p>
				{#if prepError}
					<p class="state-error" role="alert">{t('prepareError', { message: prepError })}</p>
				{/if}
				<button
					class="state-btn"
					type="button"
					disabled={preparing}
					onclick={() => void prepareDemo()}
				>
					{preparing ? t('preparingDemo') : t('prepareDemo')}
				</button>
			{/if}
		</div>
	{/if}

	{#if status === 'ready' && isNonSpatial}
		<div class="state-card glass" role="status">
			<h2>{t('nonSpatialExperiment')}</h2>
			<p>{t('nonSpatialJandaiaNotice')}</p>
			<a class="state-btn" href={labHref}>{t('openInLab')}</a>
		</div>
	{/if}

	{#if status === 'ready' && !isNonSpatial && runState && view && tick !== null}
		<div class="inspector-slot">
			<Inspector
				{locale}
				{tick}
				resident={selectedResident}
				{view}
				{engine}
				{runId}
				{mode}
				showLabLink={!isParticipant}
			>
				{#if isParticipant && runState && tick !== null}
					<ParticipantSlot
						{locale}
						{engine}
						{runId}
						agentId={effectiveSelectedId}
						currentTick={runState.current_tick}
						completed={runState.completed}
						slots={currentSnapshot?.slots ?? []}
						onupdated={async () => {
							await load(true);
						}}
					/>
					<ParticipantComposer
						{locale}
						{engine}
						{runId}
						agentId={effectiveSelectedId}
						currentTick={runState.current_tick}
						completed={runState.completed}
						others={otherResidents}
						onupdated={async () => {
							await load(true);
						}}
					/>
				{/if}
			</Inspector>
		</div>

		<div class="timeline-slot">
			<Timeline
				{locale}
				{tick}
				currentTick={runState.current_tick}
				lastTick={runState.last_tick}
				completed={runState.completed}
				onselect={selectTick}
			/>
		</div>
	{/if}
</div>

<style>
	.jandaia {
		position: relative;
		width: 100%;
		height: 100dvh;
		overflow: hidden;
		background: #081018;
		font-family: var(--font-ui);
		color: var(--text);
	}

	.topbar {
		position: absolute;
		left: 24px;
		right: 24px;
		top: 22px;
		z-index: 7;
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 14px;
	}

	.brand {
		height: 54px;
		padding: 0 18px 0 14px;
		border-radius: var(--radius-panel);
		display: flex;
		align-items: center;
		gap: 12px;
		min-width: 0;
	}

	.wordmark {
		font-family: var(--font-display);
		font-size: 29px;
		letter-spacing: 0.04em;
		line-height: 1;
		color: var(--text);
		text-transform: uppercase;
		padding-top: 3px;
		white-space: nowrap;
	}

	.vrule {
		width: 1px;
		height: 26px;
		background: var(--hair);
		flex: none;
	}

	.crumb {
		min-width: 0;
	}

	.crumb b {
		display: block;
		font: 600 13.5px/1.2 var(--font-ui);
		color: var(--text);
		letter-spacing: -0.005em;
	}

	.crumb em {
		display: block;
		font: 500 11.5px/1.3 var(--font-mono);
		font-style: normal;
		color: var(--muted);
		margin-top: 3px;
		white-space: nowrap;
	}

	.top-right {
		display: flex;
		align-items: center;
		gap: 10px;
	}

	.switch {
		height: 50px;
		display: flex;
		align-items: center;
		gap: 2px;
		padding: 4px;
		border-radius: var(--radius-panel);
	}

	.switch a {
		height: 40px;
		padding: 0 15px;
		display: flex;
		align-items: center;
		border-radius: 11px;
		font: 600 13px var(--font-ui);
		color: var(--muted);
		letter-spacing: 0.005em;
		white-space: nowrap;
		transition: background var(--motion-fast) ease;
	}

	.switch a:hover {
		color: var(--text);
		background: var(--panel-2);
	}

	.switch a.active,
	.switch a.active:hover {
		background: var(--accent);
		color: var(--accent-ink);
	}

	.status {
		cursor: pointer;
		height: 50px;
		padding: 0 15px;
		border-radius: var(--radius-panel);
		display: flex;
		align-items: center;
		gap: 9px;
		font: 500 12.5px var(--font-ui);
		color: var(--text);
		white-space: nowrap;
	}

	.status i {
		width: 8px;
		height: 8px;
		border-radius: 50%;
		display: block;
	}

	.status i.on {
		background: var(--success);
		box-shadow: 0 0 0 4px color-mix(in srgb, var(--success) 24%, transparent);
	}

	.status i.off {
		background: var(--accent);
		box-shadow: 0 0 0 4px color-mix(in srgb, var(--accent) 24%, transparent);
	}

	.status b {
		font-family: var(--font-mono);
		font-weight: 500;
		font-size: 11.5px;
		color: var(--muted);
		margin-left: 3px;
	}

	.lang-btn {
		height: 50px;
		min-width: 48px;
		padding: 0 12px;
		border-radius: var(--radius-panel);
		display: flex;
		align-items: center;
		justify-content: center;
		font: 600 11.5px var(--font-mono);
		letter-spacing: 0.04em;
		color: var(--text);
		transition: background var(--motion-fast) ease;
	}

	.lang-btn:hover {
		background: color-mix(in srgb, var(--panel) 82%, white 8%);
	}

	.map-area {
		position: absolute;
		inset: 0;
		z-index: 1;
		overflow: hidden;
	}

	.scene-frame {
		position: absolute;
		z-index: 2;
		pointer-events: none;
	}

	.ring {
		position: absolute;
		width: 5.97%;
		height: 2.9%;
		border-radius: 50%;
		transform: translate(-50%, -50%);
		border: 2px solid var(--accent);
		box-shadow:
			0 0 18px color-mix(in srgb, var(--accent) 55%, transparent),
			inset 0 0 12px color-mix(in srgb, var(--accent) 25%, transparent);
		pointer-events: none;
		animation: ring-breathe 8s ease-in-out infinite;
	}

	@keyframes ring-breathe {
		0%,
		100% {
			opacity: 1;
		}
		50% {
			opacity: 0.78;
		}
	}

	.char-tag {
		position: absolute;
		z-index: 4;
		transform: translate(-50%, -100%);
		height: 30px;
		padding: 0 11px;
		display: flex;
		align-items: center;
		gap: 6px;
		border-radius: 8px;
		background: var(--panel);
		border: 1px solid var(--accent);
		color: var(--text);
		font: 600 12px var(--font-ui);
		letter-spacing: 0.01em;
		box-shadow: 0 8px 22px rgba(0, 0, 0, 0.38);
		white-space: nowrap;
		pointer-events: none;
		-webkit-backdrop-filter: blur(14px);
		backdrop-filter: blur(14px);
	}

	.char-tag i {
		width: 6px;
		height: 6px;
		border-radius: 50%;
		background: var(--accent);
		display: block;
	}

	.char-tag::after {
		content: '';
		position: absolute;
		left: 50%;
		bottom: -6px;
		width: 10px;
		height: 10px;
		background: var(--panel-solid);
		border-right: 1px solid var(--accent);
		border-bottom: 1px solid var(--accent);
		transform: translateX(-50%) rotate(45deg) skew(8deg, 8deg);
	}

	.hotspot {
		position: absolute;
		width: 54px;
		height: 70px;
		transform: translate(-50%, -100%);
		padding: 0;
		border: none;
		border-radius: 12px;
		background: transparent;
		pointer-events: auto;
		cursor: pointer;
	}

	.hotspot::before {
		content: '';
		position: absolute;
		left: 50%;
		bottom: 1px;
		width: 72px;
		height: 22px;
		transform: translate(-50%, 45%);
		border-radius: 50%;
		border: 1.5px dashed rgba(255, 255, 255, 0.65);
		opacity: 0;
		transition: opacity var(--motion-fast) ease;
	}

	.hotspot:hover::before,
	.hotspot:focus-visible::before {
		opacity: 1;
	}

	.hotspot.selected::before {
		display: none;
	}

	.hotspot:focus-visible {
		outline: 2px solid var(--focus-ring);
		outline-offset: 2px;
	}

	.place {
		position: absolute;
		left: 24px;
		top: 94px;
		z-index: 5;
		height: 34px;
		padding: 0 13px;
		display: flex;
		align-items: center;
		gap: 8px;
		border-radius: var(--radius-pill);
		background: var(--panel);
		border: 1px solid var(--border);
		-webkit-backdrop-filter: blur(14px);
		backdrop-filter: blur(14px);
		font: 500 12.5px var(--font-ui);
		color: var(--text);
		box-shadow: 0 8px 24px rgba(0, 0, 0, 0.22);
		white-space: nowrap;
	}

	.place svg {
		color: var(--accent-2);
	}

	.place span {
		color: var(--muted);
	}

	.inspector-slot {
		position: absolute;
		right: 24px;
		top: 92px;
		bottom: 24px;
		width: 356px;
		z-index: 6;
		display: flex;
	}

	.timeline-slot {
		position: absolute;
		left: 24px;
		right: 388px;
		bottom: 24px;
		height: 60px;
		z-index: 6;
	}

	.state-card {
		position: absolute;
		left: 50%;
		top: 50%;
		transform: translate(-50%, -50%);
		z-index: 8;
		width: min(440px, calc(100% - 48px));
		border-radius: var(--radius-panel);
		padding: 26px 24px;
		display: flex;
		flex-direction: column;
		gap: 12px;
		align-items: flex-start;
	}

	.state-card h2 {
		font: 600 22px/1.15 var(--font-ui);
		letter-spacing: -0.015em;
		color: var(--text);
		margin: 0;
	}

	.state-card p {
		font: 500 13.5px/1.5 var(--font-ui);
		color: var(--muted);
		margin: 0;
	}

	.state-card .state-error {
		font-family: var(--font-mono);
		font-size: 11.5px;
		color: var(--accent);
		overflow-wrap: anywhere;
	}

	.state-btn {
		min-height: 44px;
		padding: 0 16px;
		border-radius: 10px;
		border: none;
		background: var(--accent);
		color: var(--accent-ink);
		font: 600 13.5px var(--font-ui);
		margin-top: 4px;
	}

	.state-btn:disabled {
		opacity: 0.65;
		cursor: progress;
	}

	.spinner {
		width: 22px;
		height: 22px;
		border-radius: 50%;
		border: 2px solid var(--hair);
		border-top-color: var(--accent);
		animation: spin 0.8s linear infinite;
	}

	@keyframes spin {
		to {
			transform: rotate(360deg);
		}
	}

	@media (max-width: 920px) {
		.jandaia {
			display: flex;
			flex-direction: column;
			height: auto;
			min-height: 100dvh;
			overflow: visible;
			padding-bottom: 134px;
			background: var(--panel-solid);
		}

		.topbar {
			position: sticky;
			top: 0;
			left: auto;
			right: auto;
			order: 0;
			width: 100%;
			padding: 10px 12px;
			flex-wrap: wrap;
			gap: 8px;
			background: rgba(8, 19, 34, 0.94);
			-webkit-backdrop-filter: blur(18px);
			backdrop-filter: blur(18px);
			border-bottom: 1px solid var(--border);
			z-index: 30;
		}

		.brand {
			order: 0;
			flex: 1 1 120px;
			height: 40px;
			padding: 0;
			gap: 9px;
			min-width: 0;
			background: transparent;
			border: none;
			box-shadow: none;
			-webkit-backdrop-filter: none;
			backdrop-filter: none;
		}

		.wordmark {
			font-size: 25px;
			letter-spacing: 0.03em;
		}

		.vrule {
			display: none;
		}

		.crumb b {
			font-size: 12.5px;
			line-height: 1.1;
		}

		.crumb em {
			font-size: 10px;
			max-width: 130px;
			overflow: hidden;
			text-overflow: ellipsis;
			margin-top: 2px;
		}

		.top-right {
			display: contents;
		}

		.lang-btn {
			order: 2;
			height: 40px;
			min-width: 44px;
			padding: 0 10px;
			border-radius: 10px;
			font-size: 11px;
		}

		.status {
			order: 3;
			height: 40px;
			padding: 0 11px;
			gap: 7px;
			border-radius: 10px;
			font-size: 11.5px;
		}

		.status b {
			font-size: 10.5px;
			margin-left: 1px;
		}

		.switch {
			order: 4;
			width: 100%;
			height: auto;
			padding: 3px;
			border-radius: 12px;
			background: var(--panel-2);
			box-shadow: none;
			-webkit-backdrop-filter: none;
			backdrop-filter: none;
		}

		.switch a {
			flex: 1;
			justify-content: center;
			min-height: 44px;
			border-radius: 9px;
			font-size: 12.5px;
			padding: 0 10px;
		}

		.map-area {
			position: relative;
			inset: auto;
			order: 1;
			width: 100%;
			aspect-ratio: 16 / 10;
			flex: none;
			overflow: hidden;
			border-bottom: 1px solid var(--border);
		}

		.place {
			left: 10px;
			top: 10px;
			height: 30px;
			padding: 0 10px;
			gap: 6px;
			font-size: 11.5px;
		}

		.char-tag {
			height: 25px;
			padding: 0 8px;
			font-size: 11px;
			border-radius: 7px;
		}

		.ring {
			width: 7.2%;
			height: 4.2%;
			border-width: 1.5px;
		}

		.hotspot {
			width: 44px;
			height: 52px;
		}

		.hotspot::before {
			width: 52px;
			height: 16px;
		}

		.inspector-slot {
			position: relative;
			inset: auto;
			order: 2;
			width: auto;
			margin: 12px 12px 0;
			display: block;
			z-index: 4;
		}

		.timeline-slot {
			position: fixed;
			left: 12px;
			right: 12px;
			bottom: 12px;
			order: 3;
			height: auto;
			z-index: 30;
		}

		.state-card {
			position: relative;
			left: auto;
			top: auto;
			transform: none;
			order: 2;
			width: auto;
			margin: 12px 12px 0;
			z-index: 4;
		}
	}
</style>
