<script lang="ts">
	import { onMount, untrack } from 'svelte';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { replaceState } from '$app/navigation';
	import { localeFromUrl, translate, type MessageKey } from '#lib/i18n';
	import { auth } from '#lib/auth.svelte';
	import { scenarioAgents, scenarioSpec } from '#lib/data/scenarios';
	import {
		DEFAULT_WORLD_SCENARIO,
		EngineError,
		WORLD_SCENARIOS,
		WORLD_SCENARIO_IDS,
		engineLabel,
		ensureWorldRuns,
		isEngineId,
		isWorldBranch,
		isWorldScenario,
		loadCheckpoint,
		loadCheckpoints,
		loadRunState,
		worldRunId,
		type WorldBranch,
		type WorldScenarioId
	} from '#lib/engine/client';
	import type { CheckpointResponse, EngineId } from '#lib/engine/types';
	import {
		bridgeCells,
		compareWorlds,
		firstDivergentTick,
		formatClock,
		isWorldSnapshot,
		needMemories,
		obstacleTiles,
		placeById,
		residentById,
		residentWorldEvents,
		worldFingerprint,
		type WorldEventRow,
		type WorldSnapshot
	} from '#lib/world/model';
	import BrandMark from '#lib/components/BrandMark.svelte';
	import AuthChip from '#lib/components/AuthChip.svelte';
	import WorldMap from '#lib/components/WorldMap.svelte';

	const params = page.url.searchParams;
	const initialTick = Number(params.get('tick'));

	const initialScenario: WorldScenarioId = isWorldScenario(params.get('scenario'))
		? (params.get('scenario') as WorldScenarioId)
		: DEFAULT_WORLD_SCENARIO;
	const initialAgents = scenarioAgents(initialScenario);

	let scenario = $state<WorldScenarioId>(initialScenario);
	let engine = $state<EngineId>(
		isEngineId(params.get('engine')) ? (params.get('engine') as EngineId) : 'python'
	);
	let branch = $state<WorldBranch>(
		isWorldBranch(initialScenario, params.get('branch'))
			? (params.get('branch') as WorldBranch)
			: WORLD_SCENARIOS[initialScenario].branches[0]
	);
	let tick = $state(Number.isInteger(initialTick) && initialTick >= 0 ? initialTick : 0);
	let selectedId = $state(
		initialAgents.some((agent) => agent.id === params.get('resident'))
			? (params.get('resident') as string)
			: initialAgents[0].id
	);
	let follow = $state(params.get('follow') === '1');
	let status = $state<'loading' | 'ready' | 'empty' | 'error'>('loading');
	let preparing = $state(false);
	let errorText = $state('');
	let playing = $state(false);
	let mapUnavailable = $state(false);
	let checkpoints = $state<Record<WorldBranch, Array<CheckpointResponse | null>>>({});
	let lastTick = $state(0);
	let parity = $state<{ key: string; state: 'pending' | 'ok' | 'diff' | 'unavailable' }>({
		key: '',
		state: 'pending'
	});
	const parityCache: Record<string, string | null> = {};

	const locale = $derived(localeFromUrl(page.url));
	const t = (key: MessageKey, vars?: Record<string, string | number>) =>
		translate(locale, key, vars);

	const isParticipant = $derived(auth.mode === 'oidc' && auth.membership?.role === 'participant');
	const branches = $derived(WORLD_SCENARIOS[scenario].branches);
	const agents = $derived(scenarioAgents(scenario));
	const names = $derived(Object.fromEntries(agents.map((agent) => [agent.id, agent.name])));
	const scenarioName = $derived(t(scenarioSpec(scenario).nameKey));
	const current = $derived(checkpoints[branch]?.[tick] ?? null);
	const initialObstacles = $derived(worldOf(checkpoints[branch]?.[0])?.obstacles);
	const world = $derived<WorldSnapshot | null>(
		current && isWorldSnapshot(current.snapshot.world) ? current.snapshot.world : null
	);
	const selected = $derived(residentById(world, selectedId));
	const selectedAgent = $derived(agents.find((agent) => agent.id === selectedId) ?? agents[0]);
	const events = $derived<WorldEventRow[]>(
		current
			? residentWorldEvents(
					current.snapshot.events.map((event) => ({
						tick: event.tick,
						event_id: event.event_id,
						kind: event.kind,
						payload: event.payload
					})),
					selectedId,
					tick
				)
			: []
	);
	const memories = $derived(current ? needMemories(current.snapshot, selectedId) : []);
	const tracksNeeds = $derived(selected !== undefined && 'hungry_since' in selected);
	const legend = $derived.by(() => {
		const tiles = obstacleTiles(world?.obstacles, initialObstacles);
		const bridges = world
			? bridgeCells(initialObstacles, world.width, world.height)
			: new Map<string, string>();
		const kinds = [...tiles.values()];
		return {
			river: kinds.includes('water'),
			bridge: [...bridges.keys()].some((key) => !tiles.has(key)),
			closed: kinds.includes('barrier')
		};
	});
	const worldsAtTick = $derived(
		branches.map((item) => worldOf(checkpoints[item]?.[tick])) as [
			WorldSnapshot | null,
			WorldSnapshot | null
		]
	);
	const comparison = $derived(compareWorlds(worldsAtTick[0], worldsAtTick[1]));
	const divergence = $derived(
		firstDivergentTick(
			(checkpoints[branches[0]] ?? []).map((item) => worldFingerprint(worldOf(item))),
			(checkpoints[branches[1]] ?? []).map((item) => worldFingerprint(worldOf(item)))
		)
	);
	const parityKey = $derived(`${scenario}:${engine}:${branch}:${tick}`);

	function worldOf(checkpoint: CheckpointResponse | null | undefined): WorldSnapshot | null {
		return checkpoint && isWorldSnapshot(checkpoint.snapshot.world)
			? checkpoint.snapshot.world
			: null;
	}

	function placeTitle(target: WorldSnapshot | null, placeId: string | null | undefined): string {
		if (!placeId) return '—';
		return placeById(target, placeId)?.title ?? placeId;
	}

	function goalLabel(goal: string | undefined): string {
		switch (goal) {
			case 'home':
				return t('goalHome');
			case 'schedule':
				return t('goalSchedule');
			case 'satiety':
				return t('goalSatiety');
			case 'energy':
				return t('goalEnergy');
			case 'scripted':
				return t('goalScripted');
			default:
				return t('goalIdle');
		}
	}

	function phaseLabel(phase: string): string {
		switch (phase) {
			case 'night':
				return t('phaseNight');
			case 'morning':
				return t('phaseMorning');
			case 'afternoon':
				return t('phaseAfternoon');
			default:
				return t('phaseEvening');
		}
	}

	const BRANCH_KEYS: Record<WorldBranch, MessageKey> = {
		ordinary: 'branchOrdinary',
		festival: 'branchFestival',
		open: 'branchBridgeOpen',
		closed: 'branchBridgeClosed'
	};

	function branchLabel(value: WorldBranch): string {
		return BRANCH_KEYS[value] ? t(BRANCH_KEYS[value]) : value;
	}

	function appraisalLabel(appraisal: string): string {
		if (appraisal === 'hardship') return t('appraisalHardship');
		if (appraisal === 'relief') return t('appraisalRelief');
		return appraisal;
	}

	function waitLabel(minutes: number): string {
		return minutes % 60 === 0
			? t('worldHours', { count: minutes / 60 })
			: t('worldMinutes', { count: minutes });
	}

	function eventText(event: WorldEventRow): string {
		const payload = event.payload;
		const text = (key: string) => {
			const value = payload[key];
			return typeof value === 'string' ? value : '';
		};
		switch (event.kind) {
			case 'need':
				return t(text('need') === 'energy' ? 'worldEventNeedEnergy' : 'worldEventNeedSatiety', {
					value: typeof payload.value === 'number' ? payload.value : ''
				});
			case 'depart':
				return t('worldEventDepart', {
					from: placeTitle(world, text('from')),
					to: placeTitle(world, text('to'))
				});
			case 'arrive':
				return t('worldEventArrive', { place: placeTitle(world, text('place')) });
			case 'relief':
				return t(text('need') === 'energy' ? 'worldEventReliefEnergy' : 'worldEventRelief', {
					place: placeTitle(world, text('place')),
					wait: waitLabel(typeof payload.waited_minutes === 'number' ? payload.waited_minutes : 0)
				});
			case 'block':
				return t('worldEventBlock', {
					x: typeof payload.x === 'number' ? payload.x : '',
					y: typeof payload.y === 'number' ? payload.y : ''
				});
			default:
				return t('worldEventMove', { place: placeTitle(world, text('place')) });
		}
	}

	function stateHref(lang: 'pt-BR' | 'en'): string {
		const parts = [
			['scenario', scenario],
			['engine', engine],
			['branch', branch],
			['tick', String(tick)],
			['resident', selectedId],
			...(follow ? [['follow', '1']] : []),
			...(lang === 'en' ? [['lang', 'en']] : [])
		];
		return `/world?${parts.map(([key, value]) => `${key}=${encodeURIComponent(value)}`).join('&')}`;
	}

	const languageHref = $derived(resolve(stateHref(locale === 'en' ? 'pt-BR' : 'en') as '/world'));
	const jandaiaHref = $derived(resolve((locale === 'en' ? '/?lang=en' : '/') as '/'));
	const labHref = $derived(resolve((locale === 'en' ? '/lab?lang=en' : '/lab') as '/lab'));

	// Each load gets a token so a slow answer for a previous scenario or engine
	// never overwrites the current one.
	let loadToken = 0;

	async function load() {
		const token = (loadToken += 1);
		const target = scenario;
		status = 'loading';
		errorText = '';
		try {
			const loaded: Record<WorldBranch, Array<CheckpointResponse | null>> = {};
			let last = 0;
			for (const item of WORLD_SCENARIOS[target].branches) {
				const runId = worldRunId(target, item, engine);
				const state = await loadRunState(engine, runId);
				if (token !== loadToken) return;
				if (!state || state.current_tick < state.last_tick) {
					status = 'empty';
					return;
				}
				last = state.last_tick;
				loaded[item] = await loadCheckpoints(engine, runId, state.current_tick);
				if (token !== loadToken) return;
			}
			checkpoints = loaded;
			lastTick = last;
			if (tick > last) tick = last;
			status = 'ready';
		} catch (error) {
			if (token !== loadToken) return;
			if (error instanceof EngineError && error.status === 403) {
				status = 'empty';
				return;
			}
			errorText = error instanceof Error ? error.message : String(error);
			status = 'error';
		}
	}

	async function prepare() {
		preparing = true;
		errorText = '';
		try {
			await ensureWorldRuns(scenario);
			await load();
		} catch (error) {
			errorText = error instanceof Error ? error.message : String(error);
		} finally {
			preparing = false;
		}
	}

	function setTick(next: number) {
		tick = Math.min(lastTick, Math.max(0, next));
	}

	function selectResident(id: string) {
		selectedId = id;
	}

	function switchScenario(next: WorldScenarioId) {
		if (next === scenario) return;
		scenario = next;
		playing = false;
		branch = WORLD_SCENARIOS[next].branches[0];
		const nextAgents = scenarioAgents(next);
		if (!nextAgents.some((agent) => agent.id === selectedId)) selectedId = nextAgents[0].id;
		checkpoints = {};
		void load();
	}

	function switchEngine(next: EngineId) {
		if (next === engine) return;
		engine = next;
		void load();
	}

	onMount(() => {
		void load();
	});

	$effect(() => {
		if (typeof document !== 'undefined') {
			document.documentElement.lang = locale === 'en' ? 'en' : 'pt-BR';
		}
	});

	// Keep the URL shareable without reading page.url here: replaceState
	// updates it, and reading it would re-trigger this effect.
	let writtenHref = '';
	$effect(() => {
		const href = stateHref(locale);
		if (status !== 'ready' || href === writtenHref) return;
		writtenHref = href;
		untrack(() => {
			replaceState(resolve(href as '/world'), {}).catch(() => {});
		});
	});

	$effect(() => {
		if (!playing) return;
		const timer = setInterval(() => {
			if (tick >= lastTick) {
				playing = false;
				return;
			}
			tick += 1;
		}, 700);
		return () => clearInterval(timer);
	});

	$effect(() => {
		if (status !== 'ready' || !current) return;
		const key = parityKey;
		const digest = current.state_digest;
		const other: EngineId = engine === 'python' ? 'rust' : 'python';
		const runId = worldRunId(scenario, branch, other);
		const cacheKey = `${other}:${runId}:${tick}`;
		const compare = (otherDigest: string | null | undefined) => {
			if (key !== parityKey) return;
			parity = {
				key,
				state:
					otherDigest === undefined || otherDigest === null
						? 'unavailable'
						: otherDigest === digest
							? 'ok'
							: 'diff'
			};
		};
		if (cacheKey in parityCache) {
			compare(parityCache[cacheKey]);
			return;
		}
		parity = { key, state: 'pending' };
		const handle = setTimeout(() => {
			loadCheckpoint(other, runId, tick)
				.then((response) => {
					parityCache[cacheKey] = response?.state_digest ?? null;
					compare(response?.state_digest ?? null);
				})
				.catch(() => compare(null));
		}, 150);
		return () => clearTimeout(handle);
	});

	function meterTone(value: number): string {
		if (value < 35) return 'low';
		if (value < 60) return 'mid';
		return 'high';
	}
</script>

<svelte:head>
	<title>{t('appTitleWorld')}</title>
	<meta
		name="description"
		content="Jandaia — mapa em pixel art do cais: relógio, necessidades e movimento dos residentes do Angá."
	/>
</svelte:head>

{#snippet scenarioSwitch()}
	<div class="scenario-switch" role="group" aria-label={t('worldScenario')}>
		{#each WORLD_SCENARIO_IDS as item (item)}
			<button
				type="button"
				class={{ active: scenario === item }}
				aria-pressed={scenario === item}
				onclick={() => switchScenario(item)}
			>
				{t(scenarioSpec(item).nameKey)}
			</button>
		{/each}
	</div>
{/snippet}

<div class="world-page" data-theme="jandaia">
	<header class="topbar">
		<div class="brand glass">
			<BrandMark />
			<span class="wordmark">Angá</span>
			<span class="vrule" aria-hidden="true"></span>
			<div class="crumb">
				<b>{t('world')}</b>
				<em>
					{t('worldCrumb', {
						scenario: scenarioName,
						branch: branchLabel(branch),
						engine: engineLabel(engine)
					})}
				</em>
			</div>
		</div>
		<div class="top-right">
			<nav class="switch glass" aria-label={t('workspaces')}>
				<a href={jandaiaHref}>{t('jandaia')}</a>
				<a class="active" href={resolve(stateHref(locale) as '/world')} aria-current="page">
					{t('world')}
				</a>
				{#if !isParticipant}
					<a href={labHref}>{t('lab')}</a>
				{/if}
			</nav>
			<a class="lang-btn glass" href={languageHref} aria-label={t('switchLang')}>
				{t('langButton')}
			</a>
			<AuthChip {locale} />
		</div>
	</header>

	<main class="stage">
		<section class="map-panel" aria-label={t('worldMapAria', { tick })}>
			{#if status === 'ready'}
				<WorldMap
					{world}
					{initialObstacles}
					{selectedId}
					{follow}
					{names}
					label={t('worldMapAria', { tick })}
					selectLabel={(name: string) => t('worldSelectResident', { name })}
					onSelect={selectResident}
					onUnavailable={() => (mapUnavailable = true)}
				/>
				{#if world}
					<div class="clock glass" aria-live="polite">
						<b>{t('worldClock', { day: world.clock.day, time: formatClock(world.clock) })}</b>
						<span>
							{phaseLabel(world.clock.phase)} · {t('worldTickOf', { tick, last: lastTick })}
						</span>
					</div>
				{/if}
				{#if world?.obstacles?.length}
					<ul class="legend glass" aria-label={t('worldLegend')} data-testid="world-legend">
						{#if legend.river}<li data-kind="river">
								<i aria-hidden="true"></i>{t('worldLegendRiver')}
							</li>{/if}
						{#if legend.bridge}<li data-kind="bridge">
								<i aria-hidden="true"></i>{t('worldLegendBridge')}
							</li>{/if}
						{#if legend.closed}<li data-kind="closed">
								<i aria-hidden="true"></i>{t('worldLegendClosed')}
							</li>{/if}
					</ul>
				{/if}
				{#if mapUnavailable}
					<p class="map-note glass" role="status">{t('worldMapUnavailable')}</p>
				{/if}
			{:else if status === 'loading'}
				<div class="state-card glass" role="status" aria-live="polite">
					<span class="spinner" aria-hidden="true"></span>
					<p>{t('loadingRun')}</p>
				</div>
			{:else if status === 'error'}
				<div class="state-card glass" role="alert">
					{@render scenarioSwitch()}
					<h2>{t('engineUnavailableTitle')}</h2>
					<p>{t('engineUnavailableBody', { engine: engineLabel(engine) })}</p>
					{#if errorText}<p class="detail">{errorText}</p>{/if}
					<button class="primary" type="button" onclick={() => void load()}>{t('retry')}</button>
				</div>
			{:else}
				<div class="state-card glass" role="status">
					{@render scenarioSwitch()}
					<h2>{t('noRunTitle')}</h2>
					{#if isParticipant}
						<p>{t('participantNoRuns')}</p>
					{:else}
						<p>
							{t('worldEmptyBody', {
								scenario: scenarioName,
								left: branchLabel(branches[0]),
								right: branchLabel(branches[1])
							})}
						</p>
						<button
							class="primary"
							type="button"
							disabled={preparing}
							onclick={() => void prepare()}
						>
							{preparing ? t('worldPreparing') : t('worldPrepare')}
						</button>
						{#if errorText}<p class="detail" role="alert">{errorText}</p>{/if}
					{/if}
				</div>
			{/if}
		</section>

		{#if status === 'ready'}
			<section class="timeline glass" aria-label={t('worldTickSlider')}>
				<div class="controls">
					<button
						class="icon-btn"
						type="button"
						aria-label={t('worldStepBack')}
						disabled={tick <= 0}
						onclick={() => setTick(tick - 1)}
					>
						<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
							<path d="M10 3 5 8l5 5" fill="none" stroke="currentColor" stroke-width="2" />
						</svg>
					</button>
					<button
						class="icon-btn play"
						type="button"
						aria-label={playing ? t('worldPause') : t('worldPlay')}
						aria-pressed={playing}
						onclick={() => {
							if (!playing && tick >= lastTick) tick = 0;
							playing = !playing;
						}}
					>
						{#if playing}
							<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
								<rect x="3" y="2" width="3.5" height="12" fill="currentColor" />
								<rect x="9.5" y="2" width="3.5" height="12" fill="currentColor" />
							</svg>
						{:else}
							<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
								<path d="M4 2.5v11l9-5.5z" fill="currentColor" />
							</svg>
						{/if}
					</button>
					<button
						class="icon-btn"
						type="button"
						aria-label={t('worldStepForward')}
						disabled={tick >= lastTick}
						onclick={() => setTick(tick + 1)}
					>
						<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
							<path d="m6 3 5 5-5 5" fill="none" stroke="currentColor" stroke-width="2" />
						</svg>
					</button>
				</div>
				<label class="slider">
					<span class="visually-hidden">{t('worldTickSlider')}</span>
					<input
						type="range"
						min="0"
						max={lastTick}
						step="1"
						value={tick}
						oninput={(event) => setTick(Number(event.currentTarget.value))}
					/>
				</label>
				<output class="tick-out">
					{#if world}<span class="clock-inline">
							{`${t('worldClock', { day: world.clock.day, time: formatClock(world.clock) })} · `}
						</span>{/if}{t('tickChip', { tick })}
				</output>
			</section>

			<aside class="inspector glass" aria-label={t('residentFocus')}>
				{@render scenarioSwitch()}
				<div class="segmented" role="group" aria-label={t('worldBranch')}>
					{#each branches as item (item)}
						<button
							type="button"
							class={{ active: branch === item }}
							aria-pressed={branch === item}
							onclick={() => (branch = item)}
						>
							{branchLabel(item)}
						</button>
					{/each}
				</div>
				<div class="segmented" role="group" aria-label={t('worldEngine')}>
					{#each ['python', 'rust'] as const as item (item)}
						<button
							type="button"
							class={{ active: engine === item }}
							aria-pressed={engine === item}
							onclick={() => switchEngine(item)}
						>
							{engineLabel(item)}
						</button>
					{/each}
				</div>
				<p class={`parity ${parity.key === parityKey ? parity.state : 'pending'}`} role="status">
					<i aria-hidden="true"></i>
					{#if parity.key !== parityKey || parity.state === 'pending'}
						{t('worldParityPending')}
					{:else if parity.state === 'ok'}
						{t('worldParityOk', { tick })}
					{:else if parity.state === 'diff'}
						{t('worldParityDiff', { tick })}
					{:else}
						{t('worldParityUnavailable')}
					{/if}
				</p>

				<h2 class="section-title">{t('worldResidents')}</h2>
				<div class="residents">
					{#each agents as agent (agent.id)}
						<button
							type="button"
							class={['resident-btn', { active: agent.id === selectedId }]}
							aria-pressed={agent.id === selectedId}
							onclick={() => selectResident(agent.id)}
						>
							<img src={agent.avatar} alt="" width="32" height="32" />
							<span>
								<b>{agent.name}</b>
								<small>{agent.roleKey ? t(agent.roleKey) : ''}</small>
							</span>
						</button>
					{/each}
				</div>

				<button
					type="button"
					class="follow"
					aria-pressed={follow}
					onclick={() => (follow = !follow)}
				>
					<i aria-hidden="true"></i>
					<span>
						{follow ? t('worldFollowing', { name: selectedAgent.name }) : t('worldFollow')}
					</span>
				</button>

				{#if selected}
					<div class="resident-card">
						<p class="where">
							{selected.place_id
								? t('worldAt', { place: placeTitle(world, selected.place_id) })
								: t('worldWalking', { place: placeTitle(world, selected.destination_id) })}
						</p>
						<p class="goal">
							<span>{t('worldGoal')}</span>
							<b>{goalLabel(selected.goal)}</b>
						</p>
						{#each [{ key: 'satiety', label: t('worldSatiety'), value: selected.satiety }, { key: 'energy', label: t('worldEnergy'), value: selected.energy }] as need (need.key)}
							<div class="need">
								<span class="need-label">{need.label}</span>
								<div
									class={`meter ${meterTone(need.value)}`}
									role="meter"
									aria-label={need.label}
									aria-valuemin="0"
									aria-valuemax="100"
									aria-valuenow={need.value}
								>
									<i style={`width:${need.value}%`}></i>
								</div>
								<b class="need-value">{need.value}</b>
							</div>
						{/each}
						{#if typeof selected.hungry_since === 'number'}
							<p class="episode">{t('worldHungrySince', { tick: selected.hungry_since })}</p>
						{/if}
						{#if typeof selected.tired_since === 'number'}
							<p class="episode">{t('worldTiredSince', { tick: selected.tired_since })}</p>
						{/if}
						{#if selected.scripted_to}
							<p class="scripted">
								{selected.hold_until !== null
									? t('worldScripted', {
											place: placeTitle(world, selected.scripted_to),
											tick: selected.hold_until
										})
									: t('worldScriptedOpen', { place: placeTitle(world, selected.scripted_to) })}
							</p>
						{/if}
					</div>
				{/if}

				<h2 class="section-title">{t('worldEventsTitle', { name: selectedAgent.name })}</h2>
				{#if events.length === 0}
					<p class="muted">{t('worldNoEvents')}</p>
				{:else}
					<ol class="events">
						{#each events as event (event.event_id)}
							<li>
								<span class="ev-tick">{t('tickChip', { tick: event.tick })}</span>
								<span class="ev-text">{eventText(event)}</span>
								{#if typeof event.payload.reason === 'string'}
									<small>{t('worldReason', { reason: goalLabel(event.payload.reason) })}</small>
								{/if}
							</li>
						{/each}
					</ol>
				{/if}

				{#if tracksNeeds || memories.length > 0}
					<h2 class="section-title">{t('worldNeedMemoriesTitle', { name: selectedAgent.name })}</h2>
					{#if memories.length === 0}
						<p class="muted">{t('worldNoNeedMemories')}</p>
					{:else}
						<ol class="events need-memories" data-testid="need-memories">
							{#each memories as memory (memory.memoryId)}
								<li data-kind={memory.kind}>
									<span class="ev-tick">{t('tickChip', { tick: memory.tick })}</span>
									<span class="ev-text">{memory.text}</span>
									{#each memory.evidence as evidence (evidence)}
										<small class="mono">{t('worldMemoryEvidence', { event: evidence })}</small>
									{/each}
									{#if memory.appraisal}
										<small class={`appraisal ${memory.appraisal}`}>
											{t('worldMemoryEmotion', { appraisal: appraisalLabel(memory.appraisal) })}
										</small>
									{/if}
								</li>
							{/each}
						</ol>
					{/if}
				{/if}

				<h2 class="section-title">{t('worldCompareTitle', { tick })}</h2>
				<p class="muted">
					{divergence === null ? t('worldSame') : t('worldDiverge', { tick: divergence })}
				</p>
				<div class="table-wrap">
					<table class="compare">
						<thead>
							<tr>
								<th scope="col">{t('worldCompareResident')}</th>
								<th scope="col">{branchLabel(branches[0])}</th>
								<th scope="col">{branchLabel(branches[1])}</th>
								<th scope="col">{t('worldCompareDelta')}</th>
							</tr>
						</thead>
						<tbody>
							{#each comparison as row (row.agentId)}
								<tr class={{ selected: row.agentId === selectedId }}>
									<th scope="row">{names[row.agentId] ?? row.agentId}</th>
									{#each [{ resident: row.left, world: worldsAtTick[0] }, { resident: row.right, world: worldsAtTick[1] }] as side, index (index)}
										<td>
											{#if side.resident}
												<span class="cell-place">
													{side.resident.place_id
														? placeTitle(side.world, side.resident.place_id)
														: t('worldTravelling')}
												</span>
												<span class="cell-needs">
													S {side.resident.satiety} · E {side.resident.energy}
												</span>
											{:else}—{/if}
										</td>
									{/each}
									<td
										class={`delta ${row.energyDelta < 0 ? 'neg' : row.energyDelta > 0 ? 'pos' : ''}`}
									>
										{row.energyDelta > 0 ? '+' : ''}{row.energyDelta}
									</td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
				<button
					class="secondary"
					type="button"
					disabled={tick === lastTick}
					onclick={() => setTick(lastTick)}
				>
					{t('worldGoEnd')}
				</button>
			</aside>
		{/if}
	</main>
</div>

<style>
	.world-page {
		min-height: 100vh;
		min-height: 100dvh;
		display: flex;
		flex-direction: column;
		background: #071321;
		color: var(--text);
		font-family: var(--font-ui);
	}

	.topbar {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 14px;
		padding: 16px 24px 12px;
		flex-wrap: wrap;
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
		text-transform: uppercase;
		padding-top: 3px;
	}

	.vrule {
		width: 1px;
		height: 26px;
		background: var(--hair);
	}

	.crumb b {
		display: block;
		font: 600 13.5px/1.2 var(--font-ui);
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
		flex-wrap: wrap;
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
		height: 44px;
		padding: 0 15px;
		display: flex;
		align-items: center;
		border-radius: 11px;
		font: 600 13px var(--font-ui);
		color: var(--muted);
		white-space: nowrap;
	}

	.switch a:hover {
		color: var(--text);
		background: var(--panel-2);
	}

	.switch a.active {
		background: var(--accent);
		color: var(--accent-ink);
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
		color: var(--text);
	}

	.stage {
		flex: 1;
		display: grid;
		grid-template-columns: minmax(0, 1fr) 390px;
		grid-template-rows: minmax(0, 1fr) auto;
		gap: 14px;
		padding: 0 24px 24px;
		min-height: 0;
	}

	.map-panel {
		position: relative;
		grid-column: 1;
		grid-row: 1;
		min-height: 420px;
		border-radius: var(--radius-panel);
		overflow: hidden;
		border: 1px solid var(--border);
		background: var(--scene-base);
	}

	.clock {
		position: absolute;
		left: 14px;
		top: 14px;
		padding: 10px 14px;
		border-radius: var(--radius-inner);
		display: grid;
		gap: 2px;
		pointer-events: none;
	}

	.clock b {
		font: 400 26px/1 var(--font-display);
		letter-spacing: 0.04em;
	}

	.clock span {
		font: 500 11.5px var(--font-mono);
		color: var(--muted);
	}

	.legend {
		position: absolute;
		right: 14px;
		top: 14px;
		margin: 0;
		padding: 8px 12px;
		list-style: none;
		border-radius: var(--radius-inner);
		display: grid;
		gap: 5px;
		font: 600 12px var(--font-ui);
		pointer-events: none;
	}

	.legend li {
		display: flex;
		align-items: center;
		gap: 8px;
	}

	.legend i {
		width: 12px;
		height: 12px;
		border-radius: 3px;
		border: 1px solid rgba(255, 255, 255, 0.35);
	}

	.legend [data-kind='river'] i {
		background: #0e6e77;
		box-shadow: inset 0 -3px 0 #7fe3d8;
	}

	.legend [data-kind='bridge'] i {
		background: repeating-linear-gradient(90deg, #8a5a35 0 3px, #6a4227 3px 4px);
	}

	.legend [data-kind='closed'] i {
		background: repeating-linear-gradient(90deg, #e2553d 0 3px, #fff4e0 3px 6px);
	}

	.map-note {
		position: absolute;
		left: 14px;
		right: 14px;
		bottom: 14px;
		margin: 0;
		padding: 10px 14px;
		border-radius: var(--radius-inner);
		font-size: 13px;
	}

	.state-card {
		position: absolute;
		left: 50%;
		top: 50%;
		transform: translate(-50%, -50%);
		width: min(420px, calc(100% - 32px));
		padding: 22px;
		border-radius: var(--radius-panel);
		display: grid;
		gap: 12px;
		text-align: center;
	}

	.state-card h2 {
		margin: 0;
		font: 600 18px var(--font-ui);
	}

	.state-card p {
		margin: 0;
		color: var(--muted);
		font-size: 14px;
		line-height: 1.5;
	}

	.state-card .detail {
		font: 500 12px var(--font-mono);
		word-break: break-word;
	}

	.spinner {
		width: 22px;
		height: 22px;
		margin: 0 auto;
		border-radius: 50%;
		border: 3px solid var(--hair);
		border-top-color: var(--accent-2);
		animation: spin 900ms linear infinite;
	}

	@keyframes spin {
		to {
			transform: rotate(360deg);
		}
	}

	.primary,
	.secondary {
		min-height: 44px;
		padding: 0 18px;
		border-radius: var(--radius-inner);
		font: 600 14px var(--font-ui);
		cursor: pointer;
	}

	.primary {
		border: 0;
		background: var(--accent);
		color: var(--accent-ink);
	}

	.secondary {
		border: 1px solid var(--border);
		background: var(--panel-2);
		color: var(--text);
	}

	.primary:disabled,
	.secondary:disabled,
	.icon-btn:disabled {
		opacity: 0.5;
		cursor: default;
	}

	.timeline {
		grid-column: 1;
		grid-row: 2;
		display: flex;
		align-items: center;
		gap: 14px;
		padding: 10px 14px;
		border-radius: var(--radius-panel);
	}

	.controls {
		display: flex;
		gap: 6px;
	}

	.icon-btn {
		width: 44px;
		height: 44px;
		display: grid;
		place-items: center;
		border-radius: var(--radius-inner);
		border: 1px solid var(--border);
		background: var(--panel-2);
		color: var(--text);
		cursor: pointer;
	}

	.icon-btn.play {
		background: var(--accent);
		border-color: var(--accent);
		color: var(--accent-ink);
	}

	.slider {
		flex: 1;
		display: flex;
		align-items: center;
		min-height: 44px;
	}

	.slider input {
		width: 100%;
		height: 44px;
		accent-color: var(--accent);
		cursor: pointer;
	}

	.clock-inline {
		display: none;
	}

	.tick-out {
		font: 500 12px var(--font-mono);
		color: var(--muted);
		min-width: 64px;
		text-align: right;
	}

	.inspector {
		grid-column: 2;
		grid-row: 1 / span 2;
		border-radius: var(--radius-panel);
		padding: 16px;
		overflow-y: auto;
		display: flex;
		flex-direction: column;
		gap: 12px;
		min-height: 0;
		max-height: calc(100dvh - 106px);
	}

	.segmented,
	.scenario-switch {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 4px;
		padding: 4px;
		border-radius: var(--radius-inner);
		background: var(--panel-2);
	}

	.segmented button,
	.scenario-switch button {
		min-height: 44px;
		border: 0;
		border-radius: 8px;
		background: transparent;
		color: var(--muted);
		font: 600 13px var(--font-ui);
		cursor: pointer;
	}

	.segmented button.active {
		background: var(--accent-2);
		color: #052226;
	}

	.scenario-switch button.active {
		background: var(--accent);
		color: var(--accent-ink);
	}

	.parity {
		margin: 0;
		display: flex;
		align-items: center;
		gap: 8px;
		font: 500 12px var(--font-mono);
		color: var(--muted);
	}

	.parity i {
		width: 8px;
		height: 8px;
		border-radius: 50%;
		background: var(--muted);
	}

	.parity.ok i {
		background: var(--success);
	}

	.parity.diff i {
		background: var(--accent);
	}

	.section-title {
		margin: 6px 0 0;
		font: 600 12px var(--font-mono);
		text-transform: uppercase;
		letter-spacing: 0.08em;
		color: var(--muted);
	}

	.residents {
		display: grid;
		gap: 6px;
	}

	.resident-btn {
		min-height: 52px;
		display: flex;
		align-items: center;
		gap: 10px;
		padding: 6px 10px;
		border-radius: var(--radius-inner);
		border: 1px solid var(--border);
		background: transparent;
		color: var(--text);
		text-align: left;
		cursor: pointer;
	}

	.resident-btn.active {
		border-color: var(--accent);
		background: var(--accent-soft);
	}

	.resident-btn img {
		image-rendering: pixelated;
		border-radius: 6px;
	}

	.resident-btn b {
		display: block;
		font: 600 14px var(--font-ui);
	}

	.resident-btn small {
		display: block;
		color: var(--muted);
		font-size: 12px;
	}

	.follow {
		min-height: 44px;
		display: flex;
		align-items: center;
		gap: 10px;
		padding: 0 12px;
		border-radius: var(--radius-inner);
		border: 1px solid var(--border);
		background: transparent;
		color: var(--text);
		font: 500 14px var(--font-ui);
		text-align: left;
		cursor: pointer;
	}

	.follow i {
		width: 14px;
		height: 14px;
		border-radius: 4px;
		border: 2px solid var(--muted);
	}

	.follow[aria-pressed='true'] {
		border-color: var(--accent-2);
	}

	.follow[aria-pressed='true'] i {
		border-color: var(--accent-2);
		background: var(--accent-2);
	}

	.resident-card {
		display: grid;
		gap: 10px;
		padding: 12px;
		border-radius: var(--radius-inner);
		background: var(--panel-2);
	}

	.where {
		margin: 0;
		font: 600 15px var(--font-ui);
	}

	.goal {
		margin: 0;
		display: flex;
		justify-content: space-between;
		font-size: 13px;
		color: var(--muted);
	}

	.goal b {
		color: var(--text);
	}

	.need {
		display: grid;
		grid-template-columns: 84px 1fr 30px;
		align-items: center;
		gap: 8px;
		font-size: 13px;
	}

	.need-label {
		color: var(--muted);
	}

	.need-value {
		font: 500 12px var(--font-mono);
		text-align: right;
	}

	.meter {
		height: 10px;
		border-radius: 3px;
		background: rgba(255, 255, 255, 0.1);
		overflow: hidden;
	}

	.meter i {
		display: block;
		height: 100%;
		transition: width var(--motion-panel) ease;
	}

	.meter.high i {
		background: var(--success);
	}

	.meter.mid i {
		background: #ffd166;
	}

	.meter.low i {
		background: var(--accent);
	}

	.episode {
		margin: 0;
		font: 500 12px var(--font-mono);
		color: #ffd166;
	}

	.events small.mono {
		font-family: var(--font-mono);
		word-break: break-all;
	}

	.events small.appraisal.relief {
		color: var(--accent-2);
	}

	.events small.appraisal.hardship {
		color: var(--accent);
	}

	.scripted {
		margin: 0;
		font: 500 12px var(--font-mono);
		color: var(--accent-2);
	}

	.muted {
		margin: 0;
		color: var(--muted);
		font-size: 13px;
	}

	.events {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 6px;
	}

	.events li {
		display: grid;
		grid-template-columns: 64px 1fr;
		gap: 2px 8px;
		font-size: 13px;
	}

	.ev-tick {
		font: 500 11.5px var(--font-mono);
		color: var(--muted);
		padding-top: 1px;
	}

	.events small {
		grid-column: 2;
		color: var(--muted);
		font-size: 11.5px;
	}

	.table-wrap {
		overflow-x: auto;
	}

	.compare {
		width: 100%;
		border-collapse: collapse;
		font-size: 12.5px;
	}

	.compare th,
	.compare td {
		padding: 7px 6px;
		text-align: left;
		border-bottom: 1px solid var(--hair);
		vertical-align: top;
	}

	.compare thead th {
		font: 600 11px var(--font-mono);
		color: var(--muted);
		text-transform: uppercase;
		letter-spacing: 0.04em;
	}

	.compare tr.selected th {
		color: var(--accent);
	}

	.cell-place {
		display: block;
	}

	.cell-needs {
		display: block;
		white-space: nowrap;
		font: 500 11px var(--font-mono);
		color: var(--muted);
	}

	.delta {
		font: 500 12px var(--font-mono);
	}

	.delta.neg {
		color: var(--accent);
	}

	.delta.pos {
		color: var(--success);
	}

	@media (max-width: 960px) {
		.topbar {
			padding: 10px 12px;
		}

		.stage {
			grid-template-columns: minmax(0, 1fr);
			grid-template-rows: auto;
			padding: 0 12px 16px;
		}

		.map-panel {
			grid-column: 1;
			grid-row: auto;
			min-height: 0;
			height: auto;
			aspect-ratio: 7 / 5;
		}

		.clock {
			display: none;
		}

		.legend {
			top: auto;
			right: 8px;
			bottom: 8px;
			padding: 6px 9px;
			gap: 3px;
			font-size: 11px;
		}

		.clock-inline {
			display: inline;
		}

		.slider {
			order: 3;
			flex-basis: 100%;
		}

		.tick-out {
			flex: 1;
		}

		.timeline,
		.inspector {
			grid-column: 1;
			grid-row: auto;
			max-height: none;
		}

		.timeline {
			flex-wrap: wrap;
		}
	}

	@media (prefers-reduced-motion: reduce) {
		.spinner {
			animation: none;
		}

		.meter i {
			transition: none;
		}
	}
</style>
