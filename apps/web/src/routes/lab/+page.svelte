<script lang="ts">
	import { onMount } from 'svelte';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { SvelteMap } from 'svelte/reactivity';
	import { isMessageKey, localeFromUrl, translate, type MessageKey } from '#lib/i18n';
	import { beliefKey, kindKey, provenanceKey } from '#lib/data/jandaia';
	import {
		DEFAULT_SCENARIO_ID,
		SCENARIOS,
		scenarioAgents,
		scenarioSpec
	} from '#lib/data/scenarios';
	import {
		DEFAULT_SPEC,
		RUN_SPECS,
		EngineError,
		apiPost,
		createForkPair,
		createLivePair,
		engineLabel,
		ensureDemoRuns,
		extrasForSelection,
		findSpec,
		isEngineId,
		loadAllRuns,
		loadStream,
		pairRunId,
		pairRunSpecs,
		pairSpec,
		parsePairRunId,
		subscribeStream,
		type RunLoad,
		type RunSpec,
		type StreamStatus
	} from '#lib/engine/client';
	import type { Branch, EngineId, StreamEntry } from '#lib/engine/types';
	import { buildResidentView } from '#lib/engine/view';
	import AuthChip from '#lib/components/AuthChip.svelte';
	import BrandMark from '#lib/components/BrandMark.svelte';
	import SubsystemPanel from '#lib/components/SubsystemPanel.svelte';
	import MemorySearchPanel from '#lib/components/MemorySearchPanel.svelte';
	import { SEMANTIC_EMBEDDING, semanticSearchAvailable } from '#lib/engine/memories';
	import ModelBudgetPanel from '#lib/components/ModelBudgetPanel.svelte';
	import { buildSubsystemPanels } from '#lib/subsystems/model';
	import { PRESENTERS } from '#lib/subsystems/presenters';

	const validIdPattern = /^[A-Za-z0-9._~-]{1,128}$/;
	const engineIds: EngineId[] = ['python', 'rust'];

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
	let residentId = $state<string>(
		validIdPattern.test(page.url.searchParams.get('resident') ?? '')
			? (page.url.searchParams.get('resident') as string)
			: 'carlos'
	);
	let status = $state<'loading' | 'ready' | 'empty' | 'error'>('loading');
	let runs = $state<RunLoad[]>([]);
	let preparing = $state(false);
	let prepError = $state('');
	let streamEntries = $state<StreamEntry[]>([]);
	let streamStatus = $state<StreamStatus>('connecting');
	let creatingLive = $state(false);
	let advancing = $state(false);
	let autoplaying = $state(false);
	let autoplaySpeed = $state<1 | 2 | 4>(1);
	let stopAtNextEvent = $state(false);
	let forkOpen = $state(false);
	let forkTickInput = $state(0);
	let forkBranch = $state<Branch>('receipt');
	let forking = $state(false);
	let forkError = $state('');
	let newRunOpen = $state(false);
	let newRunScenario = $state<string>(DEFAULT_SCENARIO_ID);
	let newRunBranch = $state<Branch>('receipt');
	let newRunError = $state('');
	let newRunDisabled = $state<string[]>([]);
	let newRunSemantic = $state(false);
	let semanticAvailable = $state(false);
	let actionError = $state('');
	let forkDialog = $state<HTMLDivElement>();
	let newRunDialog = $state<HTMLDivElement>();
	let interventionOpen = $state(false);
	let interventionDialog = $state<HTMLDivElement>();
	let interventionTick = $state(0);
	let interventionEventTick = $state(1);
	let interventionBranch = $state<Branch>('receipt');
	let interventionActor = $state('evaluator');
	let interventionOrigin = $state('lab-ui');
	let interventionEventId = $state('');
	let interventionKind = $state('observation');
	let interventionEvents = $state<Array<Record<string, unknown>>>([]);
	let ivText = $state('');
	let ivSpeaker = $state('');
	let ivFrom = $state('');
	let ivTo = $state('');
	let ivAmount = $state(100);
	let ivDueTick = $state(1);
	let ivLoanId = $state('loan');
	let ivJobId = $state('job');
	let ivWage = $state(100);
	let ivPayEvery = $state(1);
	let ivPropertyId = $state('cart');
	let ivPrice = $state(100);
	let ivGoodId = $state('bread');
	let ivQuantity = $state(1);
	let ivBuyer = $state('');
	let ivSeller = $state('');
	let intervening = $state(false);
	let interventionError = $state('');
	let focusReturn: HTMLElement | null = null;
	const speeds: Array<1 | 2 | 4> = [1, 2, 4];
	const interventionKinds = [
		'observation',
		'message',
		'lend',
		'repay',
		'overdue',
		'hire',
		'fire',
		'sell_property',
		'lease',
		'price',
		'trade'
	] as const;
	const interventionKindKeys: Record<string, MessageKey> = {
		observation: 'kindObservation',
		message: 'kindMessage',
		lend: 'kindLend',
		repay: 'kindRepay',
		overdue: 'kindOverdue',
		hire: 'kindHire',
		fire: 'kindFire',
		sell_property: 'kindSellProperty',
		lease: 'kindLease',
		price: 'kindPrice',
		trade: 'kindTrade'
	};

	const locale = $derived(localeFromUrl(page.url));
	const t = (key: MessageKey, vars?: Record<string, string | number>) =>
		translate(locale, key, vars);

	const selectedLoad = $derived(
		runs.find((run) => run.spec.engine === engine && run.spec.runId === runId && run.state) ??
			runs.find((run) => run.state) ??
			null
	);
	const selectedSpec = $derived(selectedLoad?.spec ?? findSpec(engine, runId) ?? DEFAULT_SPEC);
	const selectedState = $derived(selectedLoad?.state ?? null);
	const selectedScenario = $derived(
		scenarioSpec(selectedState?.scenario ?? selectedSpec.scenario ?? DEFAULT_SCENARIO_ID)
	);
	const selectedBranch = $derived(selectedState?.branch ?? selectedSpec.branch);
	const tickValue = $derived(
		tick !== null && selectedState && tick <= selectedState.current_tick
			? tick
			: (selectedState?.current_tick ?? 0)
	);
	const lastTick = $derived(selectedState?.last_tick ?? selectedScenario.lastTick);
	const ticks = $derived(Array.from({ length: lastTick + 1 }, (_, index) => index));

	const agentList = $derived(
		scenarioAgents(
			selectedState?.scenario ?? selectedSpec.scenario ?? selectedScenario.id,
			selectedState?.agents.map((agent) => agent.agent_id) ?? []
		)
	);
	const selectedResident = $derived(
		agentList.find((agent) => agent.id === residentId) ?? agentList[0]
	);
	const effectiveResidentId = $derived(selectedResident.id);
	const selectedCheckpoint = $derived(selectedLoad?.checkpoints[tickValue] ?? null);
	const snapshot = $derived(selectedCheckpoint?.snapshot ?? null);
	const subsystemPanels = $derived(
		snapshot && (selectedScenario.subsystems || snapshot.subsystems)
			? buildSubsystemPanels({
					declared: selectedScenario.subsystems ?? [],
					disabled: selectedState?.disabled_subsystems ?? [],
					states: snapshot.subsystems ?? {},
					events: snapshot.events,
					presenters: PRESENTERS,
					ctx: { t, hasKey: isMessageKey, agentName: (id) => agentName(id), tick: tickValue }
				})
			: []
	);
	const inactiveAtTick = $derived(
		(snapshot?.agent_status ?? [])
			.filter((row) => !row.active)
			.map((row) => agentName(row.agent_id))
	);
	const view = $derived(
		snapshot
			? buildResidentView(effectiveResidentId, snapshot, {
					nameFor: (id) => agentName(id)
				})
			: null
	);

	function agentName(id: string | null | undefined): string {
		if (!id) return '—';
		return agentList.find((agent) => agent.id === id)?.name ?? id;
	}

	$effect(() => {
		if (selectedResident && residentId !== selectedResident.id) {
			residentId = selectedResident.id;
		}
	});

	const engineErrors = $derived.by(() => {
		const found = new SvelteMap<EngineId, string>();
		for (const run of runs) {
			if (run.error) found.set(run.error.engine, run.error.message);
		}
		return [...found.entries()].map(([eng, message]) => ({ engine: eng, message }));
	});

	const lanes = $derived.by(() => {
		const pair = parsePairRunId(selectedSpec.runId);
		return engineIds.map((laneEngine) => {
			const spec = pair
				? {
						engine: laneEngine,
						runId: pairRunId(pair.kind, pair.branch, laneEngine, pair.suffix),
						branch: pair.branch
					}
				: RUN_SPECS.find(
						(candidate) => candidate.engine === laneEngine && candidate.branch === selectedBranch
					);
			const run = spec
				? (runs.find(
						(candidate) =>
							candidate.spec.engine === laneEngine && candidate.spec.runId === spec.runId
					) ?? null)
				: null;
			return { engine: laneEngine, run };
		});
	});

	const fullEvents = $derived.by(() => {
		const lane = lanes.find((candidate) => candidate.engine === selectedSpec.engine) ?? lanes[0];
		const run = lane?.run;
		if (!run?.state) return [];
		const latest = run.checkpoints[run.state.current_tick] ?? null;
		return latest?.snapshot.events ?? snapshot?.events ?? [];
	});

	function eventLabel(entry: { kind: string; payload: Record<string, unknown> }): string | null {
		const payload = entry.payload;
		const kind = typeof payload.kind === 'string' ? payload.kind : entry.kind;
		if (kind === 'maintenance' || kind === 'checkpoint') return null;
		if (kind === 'lend') return 'lend';
		if (kind === 'observation') return typeof payload.id === 'string' ? payload.id : 'hat';
		if (kind === 'overdue') return 'late';
		if (kind === 'repay') return 'repay';
		if (kind === 'dialogue') return 'reply';
		if (kind === 'message') {
			return typeof payload.id === 'string' ? payload.id : 'message';
		}
		return kind;
	}

	const eventLabels = $derived.by(() => {
		const labels = new SvelteMap<number, string>();
		for (const event of [...fullEvents].sort((a, b) => a.seq - b.seq)) {
			const label = eventLabel(event);
			if (!label) continue;
			if (event.kind === 'dialogue' || label === 'reply') {
				labels.set(event.tick, 'reply');
			} else if (!labels.has(event.tick)) {
				labels.set(event.tick, label);
			}
		}
		return labels;
	});

	const tickCells = $derived.by(() => {
		return ticks.map((value) => {
			const py = lanes.find((lane) => lane.engine === 'python')?.run?.checkpoints[value] ?? null;
			const rs = lanes.find((lane) => lane.engine === 'rust')?.run?.checkpoints[value] ?? null;
			return {
				tick: value,
				py: Boolean(py),
				rs: Boolean(rs),
				equal: Boolean(py && rs && py.state_digest === rs.state_digest),
				divergent: Boolean(py && rs && py.state_digest !== rs.state_digest),
				selected: value === tickValue,
				eventLabel: eventLabels.get(value) ?? null
			};
		});
	});

	// Long scenarios scroll sideways in whole columns, so no tick is cut in half.
	const LONG_TIMELINE = 12;
	const MIN_TICK_WIDTH = 48;
	let timelineScroll = $state<HTMLDivElement | null>(null);
	let timelineWidth = $state(0);
	const longTimeline = $derived(ticks.length > LONG_TIMELINE);
	const visibleTicks = $derived(
		Math.min(ticks.length, Math.max(1, Math.floor(timelineWidth / MIN_TICK_WIDTH)))
	);

	// Keep the selected tick in view.
	$effect(() => {
		const index = ticks.indexOf(tickValue);
		if (!timelineScroll || !longTimeline || index < 0 || timelineWidth === 0) return;
		const first = Math.min(
			Math.max(0, index - Math.floor(visibleTicks / 2)),
			ticks.length - visibleTicks
		);
		timelineScroll.scrollLeft = (first * timelineWidth) / visibleTicks;
	});

	const divergenceCount = $derived(tickCells.filter((cell) => cell.divergent).length);
	const comparedAll = $derived.by(() => {
		const current = selectedState?.current_tick ?? 0;
		const scoped = tickCells.slice(0, current + 1);
		return scoped.length > 0 && scoped.every((cell) => cell.py && cell.rs);
	});
	const pairRuns = $derived.by(() => {
		const pair = parsePairRunId(selectedSpec.runId);
		if (!pair) return [];
		return runs.filter((run): run is RunLoad & { state: NonNullable<RunLoad['state']> } => {
			const parsed = parsePairRunId(run.spec.runId);
			return Boolean(
				parsed &&
				parsed.kind === pair.kind &&
				parsed.branch === pair.branch &&
				parsed.suffix === pair.suffix &&
				run.state
			);
		});
	});
	const pairLeaderTick = $derived(
		pairRuns.length > 0 ? Math.max(...pairRuns.map((run) => run.state.current_tick)) : 0
	);
	const laggingRuns = $derived(
		pairRuns.filter(
			(run) =>
				run.state.current_tick < pairLeaderTick && run.state.current_tick < run.state.last_tick
		)
	);
	const isDesynced = $derived(laggingRuns.length > 0);
	const laggingEngine = $derived(laggingRuns[0]?.spec.engine ?? null);
	const laggingTick = $derived(laggingRuns[0]?.state.current_tick ?? 0);
	const allIncompleteTargets = $derived.by(() => {
		if (pairRuns.length > 0) {
			return pairRuns.filter((run) => run.state.current_tick < run.state.last_tick);
		}
		if (selectedLoad?.state && selectedLoad.state.current_tick < selectedLoad.state.last_tick) {
			return [selectedLoad];
		}
		return [];
	});
	const advanceTargets = $derived(
		pairRuns.length > 0 && isDesynced ? laggingRuns : allIncompleteTargets
	);
	const advanceTickLabel = $derived(
		isDesynced && laggingEngine
			? t('advanceEngine', { engine: engineLabel(laggingEngine) })
			: advancing && !autoplaying
				? t('advancing')
				: t('advanceTick')
	);

	const forkParents = $derived.by(() => {
		const parents: { python?: string; rust?: string } = {};
		for (const lane of lanes) {
			if (lane.run?.state) parents[lane.engine] = lane.run.spec.runId;
		}
		return parents;
	});
	const canFork = $derived(Boolean(selectedState && forkParents.python && forkParents.rust));
	const canIntervene = $derived(Boolean(selectedState && forkParents.python && forkParents.rust));
	const interventionTickValid = $derived(
		Number.isInteger(interventionTick) &&
			interventionTick >= 0 &&
			interventionTick <= (selectedState?.current_tick ?? -1)
	);
	const forkTickValid = $derived(
		Number.isInteger(forkTickInput) &&
			forkTickInput >= 0 &&
			forkTickInput <= (selectedState?.current_tick ?? -1)
	);

	const runRows = $derived.by(() => {
		return runs
			.filter((run): run is RunLoad & { state: NonNullable<RunLoad['state']> } =>
				Boolean(run.state)
			)
			.map((run) => {
				const pair = pairSpec(run.spec);
				const pairRun = runs.find(
					(candidate) =>
						candidate.spec.engine === pair.engine && candidate.spec.runId === pair.runId
				);
				const own = run.checkpoints[tickValue] ?? null;
				const other = pairRun?.checkpoints[tickValue] ?? null;
				const statusKey: MessageKey =
					own && other
						? own.state_digest === other.state_digest
							? 'statusIdentical'
							: 'statusDivergent'
						: run.state.completed
							? 'statusComplete'
							: 'statusInProgress';
				return {
					run,
					selected: run.spec.engine === engine && run.spec.runId === runId,
					statusKey,
					statusTone:
						statusKey === 'statusIdentical' ? 'ok' : statusKey === 'statusDivergent' ? 'warn' : ''
				};
			});
	});

	const pairCheckpoint = $derived.by(() => {
		const pair = pairSpec(selectedSpec);
		const pairRun = runs.find(
			(candidate) => candidate.spec.engine === pair.engine && candidate.spec.runId === pair.runId
		);
		return pairRun?.checkpoints[tickValue] ?? null;
	});

	const digestShort = $derived(
		selectedCheckpoint
			? `${selectedCheckpoint.state_digest.slice(0, 6)}…${selectedCheckpoint.state_digest.slice(-4)}`
			: '—'
	);

	const digestStatus = $derived(
		selectedCheckpoint && pairCheckpoint
			? selectedCheckpoint.state_digest === pairCheckpoint.state_digest
				? 'ok'
				: 'warn'
			: 'missing'
	);

	const digestStatusKey = $derived(
		digestStatus === 'ok'
			? 'identicalBoth'
			: digestStatus === 'warn'
				? 'divergentBoth'
				: 'missingCheckpoint'
	);

	const wsLabel = $derived(
		t(
			streamStatus === 'connected'
				? 'wsConnected'
				: streamStatus === 'connecting'
					? 'wsConnecting'
					: streamStatus === 'reconnecting'
						? 'wsReconnecting'
						: 'wsDisconnected'
		)
	);

	const feedEntries = $derived(
		[...streamEntries]
			.filter((entry) => entry.tick <= tickValue)
			.sort((a, b) => b.seq - a.seq)
			.slice(0, 4)
	);

	const headlineText = $derived(
		view?.headline.kind === 'empty'
			? t('noRecords')
			: view?.headline.kind === 'dialogue'
				? `“${view.headline.text}”`
				: view?.headline.kind === 'memory'
					? view.headline.text
					: ''
	);

	const headlineEyebrow = $derived(
		view?.headline.kind === 'empty'
			? t('emptyEyebrow', { tick: tickValue })
			: view?.headline.kind === 'dialogue'
				? t('dialogueEyebrow', { tick: tickValue })
				: t('memoryEyebrow', { tick: tickValue })
	);

	const attribution = $derived.by(() => {
		if (!view || view.headline.kind === 'empty') return null;
		if (view.headline.kind === 'memory') {
			return `${selectedResident.name} · ${t(kindKey(view.headline.memoryKind))}`;
		}
		if (view.headline.isSpeaker) {
			if (!view.headline.subjectId) {
				return t('dialogueReported', {
					from: agentName(view.headline.speakerId),
					to: agentName(view.headline.toId)
				});
			}
			return t('dialogueAbout', {
				from: agentName(view.headline.speakerId),
				to: agentName(view.headline.toId),
				subject: agentName(view.headline.subjectId)
			});
		}
		return t('dialogueReported', {
			from: agentName(view.headline.speakerId),
			to: agentName(view.headline.toId)
		});
	});

	const beliefTone = $derived(
		view?.belief.value === 'paid'
			? 'ok'
			: view?.belief.value === 'open'
				? 'info'
				: view?.belief.value === 'overdue'
					? 'warn'
					: 'none'
	);

	const metrics = $derived.by(() => {
		if (!view) return [];
		return [
			{ label: t('trust'), value: view.relationship.trust },
			{ label: t('affection'), value: view.relationship.affection },
			{ label: t('attraction'), value: view.relationship.attraction }
		].filter((metric): metric is { label: string; value: number } => metric.value !== null);
	});

	function query(params: Array<[string, string | number | null | undefined]>): string {
		return params
			.filter((entry): entry is [string, string | number] => entry[1] !== null && entry[1] !== '')
			.map(([key, value]) => `${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`)
			.join('&');
	}

	const stateQuerySuffix = $derived(
		query([
			['engine', engine],
			['run', runId],
			['tick', tickValue],
			['resident', effectiveResidentId],
			['mode', mode === 'live' ? 'live' : null],
			['lang', locale === 'en' ? 'en' : null]
		])
	);

	const jandaiaHref = $derived(resolve(`/?${stateQuerySuffix}`));
	// /world opens Quay Days by default; other world scenarios go in the query.
	const worldHref = $derived(
		resolve(
			`/world${
				selectedScenario.id === 'footbridge'
					? `?scenario=footbridge${locale === 'en' ? '&lang=en' : ''}`
					: locale === 'en'
						? '?lang=en'
						: ''
			}` as '/world'
		)
	);
	const pairedHref = $derived(
		resolve((locale === 'en' ? '/lab/paired?lang=en' : '/lab/paired') as '/lab/paired')
	);
	const languageHref = $derived(
		resolve(
			locale === 'en'
				? `/lab?${query([
						['engine', engine],
						['run', runId],
						['tick', tickValue],
						['resident', effectiveResidentId],
						['mode', mode === 'live' ? 'live' : null]
					])}`
				: `/lab?${query([
						['engine', engine],
						['run', runId],
						['tick', tickValue],
						['resident', effectiveResidentId],
						['mode', mode === 'live' ? 'live' : null],
						['lang', 'en']
					])}`
		)
	);
	const scenarioName = $derived(t(selectedScenario.nameKey));
	const scenarioBranches = $derived(selectedScenario.branches);

	function shortDigest(digest: string): string {
		return `${digest.slice(0, 6)}…${digest.slice(-4)}`;
	}

	function entryKindLabel(kind: string): string {
		const keys: Record<string, MessageKey> = {
			checkpoint: 'streamEntryCheckpoint',
			event: 'streamEntryEvent',
			dialogue: 'streamEntryDialogue',
			maintenance: 'streamEntryMaintenance'
		};
		return t(keys[kind] ?? 'streamEntryEvent');
	}

	function entryDetail(entry: StreamEntry): string {
		const payload = entry.payload;
		if (entry.kind === 'checkpoint') {
			const digest = typeof payload.state_digest === 'string' ? payload.state_digest : '';
			return digest ? `sha256:${shortDigest(digest)}` : '—';
		}
		if (entry.kind === 'dialogue') {
			const id = typeof payload.id === 'string' ? payload.id : '';
			const action = typeof payload.action === 'string' ? payload.action : '';
			return action ? `${id} · ${action}` : id || '—';
		}
		if (entry.kind === 'maintenance') {
			const retired = Array.isArray(payload.retired) ? payload.retired.map(String) : [];
			return retired.length > 0 ? retired.join(', ') : '∅';
		}
		if (entry.kind === 'event') {
			const from = typeof payload.from === 'string' ? payload.from : '';
			const to = typeof payload.to === 'string' ? payload.to : '';
			const amount = typeof payload.amount === 'number' ? String(payload.amount) : '';
			if (from && to) return `${from} → ${to}${amount ? ` · ${amount}` : ''}`;
			const id = typeof payload.id === 'string' ? payload.id : '';
			const text = typeof payload.text === 'string' ? payload.text : '';
			const kind = typeof payload.kind === 'string' ? payload.kind : '';
			return id && text ? `${id} · ${text}` : id || text || kind || '—';
		}
		return entry.kind;
	}

	function widthFor(value: number): string {
		return `${Math.min(100, Math.abs(value) * 100)}%`;
	}

	function formatValue(value: number): string {
		const fixed = value.toFixed(2);
		return fixed === '-0.00' ? '0.00' : fixed;
	}

	async function load(options: { silent?: boolean; followLatest?: boolean } = {}) {
		const previousTick = tick;
		const previousCurrent = selectedState?.current_tick ?? null;
		if (!options.silent) status = 'loading';
		const result = await loadAllRuns(extrasForSelection(runId));
		runs = result;
		const chosen =
			result.find((run) => run.spec.engine === engine && run.spec.runId === runId && run.state) ??
			result.find((run) => run.state);
		if (chosen?.state) {
			if (chosen.spec.engine !== engine) engine = chosen.spec.engine;
			if (chosen.spec.runId !== runId) runId = chosen.spec.runId;
			const follow =
				options.followLatest &&
				previousTick !== null &&
				previousCurrent !== null &&
				previousTick >= previousCurrent;
			if (tick === null || tick > chosen.state.current_tick || follow) {
				tick = chosen.state.current_tick;
			}
			status = 'ready';
		} else if (result.some((run) => run.error)) {
			status = 'error';
		} else {
			status = 'empty';
		}
	}

	async function prepareDemo() {
		preparing = true;
		prepError = '';
		try {
			await ensureDemoRuns();
			await load();
		} catch (error) {
			prepError = error instanceof EngineError ? error.message : String(error);
		} finally {
			preparing = false;
		}
	}

	function selectNewRunScenario(scenarioId: string) {
		newRunScenario = scenarioId;
		newRunDisabled = [];
		const spec = scenarioSpec(scenarioId);
		if (!spec.branches.includes(newRunBranch)) {
			newRunBranch = spec.defaultBranch;
		}
	}

	function openNewRun() {
		if (creatingLive) return;
		focusReturn = document.activeElement instanceof HTMLElement ? document.activeElement : null;
		newRunScenario = selectedScenario.id;
		newRunBranch = selectedScenario.branches.includes(selectedBranch)
			? selectedBranch
			: selectedScenario.defaultBranch;
		newRunError = '';
		newRunDisabled = [];
		newRunSemantic = false;
		newRunOpen = true;
		void semanticSearchAvailable().then((available) => {
			semanticAvailable = available;
			if (!available) newRunSemantic = false;
		});
		requestAnimationFrame(() => {
			const active = newRunDialog?.querySelector<HTMLElement>('.scenario-option.active');
			(active ?? newRunDialog)?.focus();
		});
	}

	function toggleNewRunSubsystem(name: string) {
		newRunDisabled = newRunDisabled.includes(name)
			? newRunDisabled.filter((item) => item !== name)
			: [...newRunDisabled, name].sort();
	}

	function subsystemTitle(name: string): string {
		const presenter = PRESENTERS[name];
		return presenter?.titleKey ? t(presenter.titleKey) : name;
	}

	function closeNewRun() {
		if (creatingLive) return;
		newRunOpen = false;
		newRunError = '';
		focusReturn?.focus();
		focusReturn = null;
	}

	async function submitNewRun() {
		if (creatingLive) return;
		const scenario = scenarioSpec(newRunScenario);
		if (!scenario.branches.includes(newRunBranch)) return;
		autoplaying = false;
		creatingLive = true;
		newRunError = '';
		actionError = '';
		try {
			const specs = await createLivePair(
				scenario.id,
				newRunBranch,
				newRunDisabled,
				newRunSemantic ? SEMANTIC_EMBEDDING : null
			);
			const primary = specs.find((spec) => spec.engine === 'python') ?? specs[0];
			engine = primary.engine;
			runId = primary.runId;
			tick = 0;
			mode = 'live';
			const first =
				scenarioAgents(scenario.id).find((agent) => agent.id === scenario.responderAgentId) ??
				scenarioAgents(scenario.id)[0];
			if (first) residentId = first.id;
			newRunOpen = false;
			await load();
			focusReturn?.focus();
			focusReturn = null;
		} catch (error) {
			const message = error instanceof EngineError ? error.message : String(error);
			newRunError = t('createError', { message });
		} finally {
			creatingLive = false;
		}
	}

	async function advanceBy(toEnd: boolean) {
		if (advancing) return;
		const targets = toEnd ? allIncompleteTargets : advanceTargets;
		if (targets.length === 0) return;
		const previousTick = tick;
		advancing = true;
		actionError = '';
		mode = 'live';
		try {
			const results = await Promise.allSettled(
				targets.map(async (target) => {
					const state = target.state;
					if (!state) return;
					const untilTick = toEnd
						? state.last_tick
						: Math.min(state.current_tick + 1, state.last_tick);
					await apiPost(
						target.spec.engine,
						`runs/${encodeURIComponent(target.spec.runId)}/advance`,
						{ version: 1, run_id: target.spec.runId, until_tick: untilTick }
					);
				})
			);
			const failed = results.find((result) => result.status === 'rejected');
			if (failed?.status === 'rejected') {
				const reason: unknown = failed.reason;
				const message = reason instanceof EngineError ? reason.message : String(reason);
				actionError =
					reason instanceof EngineError && reason.status === 502
						? t('advanceErrorModel')
						: t('advanceError', { message });
				autoplaying = false;
			}
		} finally {
			await load({ silent: true, followLatest: true });
			advancing = false;
			if (autoplaying) {
				if (advanceTargets.length === 0) {
					autoplaying = false;
				} else if (stopAtNextEvent && !toEnd) {
					const current = selectedState?.current_tick ?? null;
					if (
						current !== null &&
						current !== previousTick &&
						fullEvents.some((event) => event.tick === current)
					) {
						autoplaying = false;
					}
				}
			}
		}
	}

	function selectRun(spec: RunSpec) {
		autoplaying = false;
		engine = spec.engine;
		runId = spec.runId;
		const target = runs.find(
			(candidate) => candidate.spec.engine === spec.engine && candidate.spec.runId === spec.runId
		)?.state;
		if (target && tick !== null && tick > target.current_tick) {
			tick = target.current_tick;
		}
	}

	function selectTick(next: number) {
		if (next < 0 || next > (selectedState?.current_tick ?? 0)) return;
		tick = next;
	}

	function exportJson() {
		if (!selectedLoad || selectedState === null) return;
		const payload = {
			engine,
			run_id: runId,
			state: selectedState,
			checkpoint: selectedCheckpoint
		};
		const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
		const url = URL.createObjectURL(blob);
		const anchor = document.createElement('a');
		anchor.href = url;
		anchor.download = `anga-${runId}-tick${tickValue}.json`;
		anchor.click();
		URL.revokeObjectURL(url);
	}

	onMount(() => {
		void load();
	});

	$effect(() => {
		if (typeof document !== 'undefined') {
			document.documentElement.lang = locale === 'en' ? 'en' : 'pt-BR';
			document.title = t('appTitleLab');
		}
	});

	$effect(() => {
		if (status !== 'ready') return;
		const currentEngine = engine;
		const currentRun = runId;
		const live = mode === 'live';
		let cancelled = false;
		let stop: (() => void) | undefined;
		streamEntries = [];
		streamStatus = 'disconnected';
		void (async () => {
			try {
				const response = await loadStream(currentEngine, currentRun, 0, 100);
				if (cancelled) return;
				const bySeq = new SvelteMap<number, StreamEntry>();
				for (const entry of response.entries) bySeq.set(entry.seq, entry);
				streamEntries = [...bySeq.values()].sort((a, b) => a.seq - b.seq);
				if (!live) return;
				streamStatus = 'connecting';
				stop = subscribeStream(currentEngine, currentRun, response.next_seq, {
					onStatus: (next) => {
						if (!cancelled) streamStatus = next;
					},
					onEntries: (entries) => {
						if (cancelled) return;
						for (const entry of entries) bySeq.set(entry.seq, entry);
						streamEntries = [...bySeq.values()].sort((a, b) => a.seq - b.seq);
					}
				});
			} catch {
				if (!cancelled) streamStatus = 'disconnected';
			}
		})();
		return () => {
			cancelled = true;
			stop?.();
		};
	});

	function toggleMode(next: 'replay' | 'live') {
		if (next === 'replay') autoplaying = false;
		mode = next;
	}

	function toggleAutoplay() {
		if (advanceTargets.length === 0) return;
		autoplaying = !autoplaying;
	}

	function interventionKindLabel(kind: string): string {
		return t(interventionKindKeys[kind] ?? 'kindObservation');
	}

	function jobStatusKey(status: string): MessageKey {
		return status === 'ended' ? 'jobEnded' : 'jobActive';
	}

	function interventionTickLabel(value: unknown): string | number {
		return typeof value === 'number' || typeof value === 'string' ? value : '—';
	}

	function openIntervention() {
		if (!canIntervene || !selectedState) return;
		focusReturn = document.activeElement instanceof HTMLElement ? document.activeElement : null;
		const forkTick = Math.min(tickValue, selectedState.current_tick);
		interventionTick = forkTick;
		interventionEventTick = Math.min(forkTick + 1, selectedState.last_tick);
		interventionBranch = selectedBranch;
		interventionActor = 'evaluator';
		interventionOrigin = 'lab-ui';
		interventionEventId = `event_${Date.now().toString(36)}`;
		interventionKind = 'observation';
		const first = selectedState.agents[0]?.agent_id ?? 'carlos';
		const second = selectedState.agents[1]?.agent_id ?? first;
		ivText = '';
		ivSpeaker = first;
		ivFrom = first;
		ivTo = second;
		ivAmount = 100;
		ivDueTick = Math.min(forkTick + 2, selectedState.last_tick);
		ivLoanId = 'loan';
		ivJobId = 'job';
		ivWage = 100;
		ivPayEvery = 1;
		ivPropertyId = 'cart';
		ivPrice = 100;
		ivGoodId = 'bread';
		ivQuantity = 1;
		ivBuyer = second;
		ivSeller = first;
		interventionEvents = [];
		interventionError = '';
		interventionOpen = true;
		requestAnimationFrame(() => {
			const input = interventionDialog?.querySelector<HTMLInputElement>('#intervention-fork-tick');
			(input ?? interventionDialog)?.focus();
		});
	}

	function closeIntervention() {
		if (intervening) return;
		interventionOpen = false;
		interventionError = '';
		focusReturn?.focus();
		focusReturn = null;
	}

	function buildInterventionEvent(): Record<string, unknown> | null {
		if (!selectedState) return null;
		const forkTick = Number(interventionTick);
		const eventTick = Number(interventionEventTick);
		const eventId = interventionEventId.trim();
		if (
			!Number.isInteger(forkTick) ||
			forkTick < 0 ||
			forkTick > selectedState.current_tick ||
			!Number.isInteger(eventTick) ||
			eventTick <= forkTick ||
			eventTick > selectedState.last_tick ||
			!validIdPattern.test(eventId) ||
			!interventionActor.trim() ||
			!interventionOrigin.trim()
		) {
			return null;
		}
		const base: Record<string, unknown> = {
			id: eventId,
			tick: eventTick,
			kind: interventionKind
		};
		const integer = (value: number, min: number): number | null =>
			Number.isInteger(value) && value >= min ? value : null;
		if (interventionKind === 'observation') {
			if (!ivText.trim()) return null;
			return { ...base, text: ivText.trim() };
		}
		if (interventionKind === 'message') {
			if (!ivText.trim() || !ivSpeaker.trim()) return null;
			return { ...base, speaker: ivSpeaker.trim(), text: ivText.trim() };
		}
		if (interventionKind === 'lend') {
			const amount = integer(Number(ivAmount), 1);
			const due = integer(Number(ivDueTick), 0);
			if (!ivFrom.trim() || !ivTo.trim() || amount === null || due === null) return null;
			return { ...base, from: ivFrom.trim(), to: ivTo.trim(), amount, due_tick: due };
		}
		if (interventionKind === 'repay') {
			const amount = integer(Number(ivAmount), 1);
			if (!ivLoanId.trim() || amount === null) return null;
			return { ...base, loan_id: ivLoanId.trim(), amount };
		}
		if (interventionKind === 'overdue') {
			if (!ivLoanId.trim()) return null;
			return { ...base, loan_id: ivLoanId.trim() };
		}
		if (interventionKind === 'hire') {
			const wage = integer(Number(ivWage), 1);
			const period = integer(Number(ivPayEvery), 1);
			if (!ivFrom.trim() || !ivTo.trim() || !ivJobId.trim() || wage === null || period === null) {
				return null;
			}
			return {
				...base,
				employer: ivFrom.trim(),
				employee: ivTo.trim(),
				wage,
				pay_every: period,
				job_id: ivJobId.trim()
			};
		}
		if (interventionKind === 'fire') {
			if (!ivJobId.trim()) return null;
			return { ...base, job_id: ivJobId.trim() };
		}
		if (interventionKind === 'sell_property') {
			const price = integer(Number(ivPrice), 0);
			if (!ivPropertyId.trim() || !ivFrom.trim() || !ivTo.trim() || price === null) return null;
			return {
				...base,
				property_id: ivPropertyId.trim(),
				from: ivFrom.trim(),
				to: ivTo.trim(),
				price
			};
		}
		if (interventionKind === 'lease') {
			if (!ivPropertyId.trim() || !ivFrom.trim() || !ivTo.trim()) return null;
			return {
				...base,
				property_id: ivPropertyId.trim(),
				from: ivFrom.trim(),
				to: ivTo.trim()
			};
		}
		if (interventionKind === 'price') {
			const price = integer(Number(ivPrice), 0);
			if (!ivGoodId.trim() || price === null) return null;
			return { ...base, good_id: ivGoodId.trim(), price };
		}
		if (interventionKind === 'trade') {
			const quantity = integer(Number(ivQuantity), 1);
			if (!ivBuyer.trim() || !ivSeller.trim() || !ivGoodId.trim() || quantity === null) {
				return null;
			}
			return {
				...base,
				buyer: ivBuyer.trim(),
				seller: ivSeller.trim(),
				good_id: ivGoodId.trim(),
				quantity
			};
		}
		return null;
	}

	function interventionEventsOf(intervention: {
		events?: Array<Record<string, unknown>>;
		event?: Record<string, unknown>;
	}): Array<Record<string, unknown>> {
		return intervention.events ?? (intervention.event ? [intervention.event] : []);
	}

	function interventionTicksText(intervention: {
		events?: Array<Record<string, unknown>>;
		event?: Record<string, unknown>;
	}): string {
		return interventionEventsOf(intervention)
			.map((event) => interventionTickLabel(event.tick))
			.join(', ');
	}

	function addInterventionEvent() {
		if (!selectedState) return;
		if (interventionEvents.length >= 20) {
			interventionError = t('interventionInvalid');
			return;
		}
		const event = buildInterventionEvent();
		if (!event) {
			interventionError = t('interventionInvalid');
			return;
		}
		if (interventionEvents.some((item) => item.id === event.id)) {
			interventionError = t('interventionInvalid');
			return;
		}
		interventionEvents = [...interventionEvents, event];
		interventionError = '';
		interventionEventId = `event_${Date.now().toString(36)}${Math.random().toString(36).slice(2, 4)}`;
		if (interventionKind === 'observation' || interventionKind === 'message') {
			ivText = '';
		}
	}

	function removeInterventionEvent(index: number) {
		interventionEvents = interventionEvents.filter((_, itemIndex) => itemIndex !== index);
	}

	async function submitIntervention() {
		if (!selectedState || intervening) return;
		const parents = forkParents;
		if (!parents.python || !parents.rust) {
			interventionError = t('interventionNeedsPair');
			return;
		}
		const parentByEngine: Record<EngineId, string> = {
			python: parents.python,
			rust: parents.rust
		};
		const currentEvent = buildInterventionEvent();
		const events = [...interventionEvents];
		if (currentEvent) events.push(currentEvent);
		if (events.length === 0 || events.length > 20) {
			interventionError = t('interventionInvalid');
			return;
		}
		const forkTick = Number(interventionTick);
		const lastTick = selectedState.last_tick;
		if (
			events.some((event) => {
				const eventTick = event.tick;
				return (
					typeof eventTick !== 'number' ||
					!Number.isInteger(eventTick) ||
					eventTick <= forkTick ||
					eventTick > lastTick
				);
			}) ||
			new Set(events.map((event) => String(event.id))).size !== events.length
		) {
			interventionError = t('interventionInvalid');
			return;
		}
		const branch = interventionBranch;
		intervening = true;
		interventionError = '';
		try {
			const suffix = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 5)}`;
			const interventionId = `iv-${suffix}`;
			const specs = pairRunSpecs('fork', branch, suffix, selectedScenario.id);
			await Promise.all(
				specs.map(async (spec) => {
					const parentRunId = parentByEngine[spec.engine];
					await apiPost(spec.engine, `runs/${encodeURIComponent(parentRunId)}/interventions`, {
						version: 1,
						run_id: parentRunId,
						intervention_id: interventionId,
						fork_run_id: spec.runId,
						tick: forkTick,
						actor: interventionActor.trim(),
						origin: interventionOrigin.trim(),
						events,
						branch: spec.branch
					});
				})
			);
			const primary = specs.find((spec) => spec.engine === 'python') ?? specs[0];
			autoplaying = false;
			interventionOpen = false;
			engine = primary.engine;
			runId = primary.runId;
			tick = forkTick;
			focusReturn?.focus();
			focusReturn = null;
			await load();
		} catch (error) {
			const message = error instanceof EngineError ? error.message : String(error);
			interventionError = t('interventionError', { message });
		} finally {
			intervening = false;
		}
	}

	function openFork() {
		if (!canFork || !selectedState) return;
		focusReturn = document.activeElement instanceof HTMLElement ? document.activeElement : null;
		forkTickInput = Math.min(tickValue, selectedState.current_tick);
		forkBranch = selectedBranch;
		forkError = '';
		forkOpen = true;
		requestAnimationFrame(() => {
			const input = forkDialog?.querySelector<HTMLInputElement>('#fork-tick');
			(input ?? forkDialog)?.focus();
		});
	}

	function closeFork() {
		if (forking) return;
		forkOpen = false;
		forkError = '';
		focusReturn?.focus();
		focusReturn = null;
	}

	function handleWindowKeydown(event: KeyboardEvent) {
		const dialog = forkOpen
			? forkDialog
			: newRunOpen
				? newRunDialog
				: interventionOpen
					? interventionDialog
					: null;
		if (!dialog) return;
		if (event.key === 'Escape') {
			event.preventDefault();
			if (forkOpen) closeFork();
			else if (interventionOpen) closeIntervention();
			else closeNewRun();
			return;
		}
		if (event.key !== 'Tab') return;
		const focusables = Array.from(
			dialog.querySelectorAll<HTMLElement>(
				'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
			)
		).filter((element) => element.offsetParent !== null);
		if (focusables.length === 0) {
			event.preventDefault();
			return;
		}
		const first = focusables[0];
		const last = focusables[focusables.length - 1];
		const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
		if (event.shiftKey) {
			if (active === first || !dialog.contains(active)) {
				event.preventDefault();
				last.focus();
			}
		} else if (active === last) {
			event.preventDefault();
			first.focus();
		}
	}

	function branchAvailable(branch: Branch): boolean {
		return runs.some(
			(run) => run.state?.scenario === selectedScenario.id && run.state.branch === branch
		);
	}

	function switchBranch(branch: Branch) {
		if (branch === selectedBranch) return;
		autoplaying = false;
		const target =
			runs.find(
				(run) =>
					run.state?.scenario === selectedScenario.id &&
					run.state.branch === branch &&
					run.spec.engine === engine
			) ??
			runs.find(
				(run) => run.state?.scenario === selectedScenario.id && run.state.branch === branch
			);
		if (target) selectRun(target.spec);
	}

	async function submitFork() {
		if (!selectedState || !forkTickValid || forking) return;
		const parents = forkParents;
		if (!parents.python || !parents.rust) {
			forkError = t('forkNeedsPair');
			return;
		}
		forking = true;
		forkError = '';
		try {
			const specs = await createForkPair(
				forkBranch,
				{ python: parents.python, rust: parents.rust },
				forkTickInput,
				selectedScenario.id
			);
			const primary = specs.find((spec) => spec.engine === 'python') ?? specs[0];
			autoplaying = false;
			forkOpen = false;
			engine = primary.engine;
			runId = primary.runId;
			tick = forkTickInput;
			focusReturn?.focus();
			focusReturn = null;
			await load();
		} catch (error) {
			const message = error instanceof EngineError ? error.message : String(error);
			forkError = t('forkError', { message });
		} finally {
			forking = false;
		}
	}

	$effect(() => {
		if (!autoplaying) return;
		const interval = Math.max(400, Math.round(1600 / autoplaySpeed));
		const timer = window.setInterval(() => {
			if (advanceTargets.length === 0) {
				autoplaying = false;
				return;
			}
			if (!advancing) void advanceBy(false);
		}, interval);
		return () => window.clearInterval(timer);
	});
</script>

<svelte:head>
	<title>{t('appTitleLab')}</title>
	<meta
		name="description"
		content="Angá Lab — compare execuções Python e Rust, checkpoints e o stream do experimento."
	/>
</svelte:head>

<svelte:window onkeydown={handleWindowKeydown} />

<div class="lab-root" data-theme="lab">
	<aside class="sidebar">
		{#if selectedScenario.spatial}
			<a class="side-brand" href={jandaiaHref}>
				<BrandMark />
				<span class="brand-name">Angá <b>Lab</b></span>
				<span class="lab-badge">LAB</span>
			</a>
		{:else}
			<div class="side-brand">
				<BrandMark />
				<span class="brand-name">Angá <b>Lab</b></span>
				<span class="lab-badge">LAB</span>
			</div>
		{/if}

		<div class="side-label">{t('experiment')}</div>
		<div class="exp-title">{scenarioName}</div>
		<div class="exp-meta">
			{t('experimentMeta', {
				seed: selectedState?.seed ?? selectedScenario.seed,
				ticks: selectedState ? selectedState.last_tick + 1 : selectedScenario.lastTick + 1,
				residents: selectedState ? agentList.length : selectedScenario.agents.length
			})}
		</div>
		<div class="branch-switch" role="group" aria-label={t('branchLabel')}>
			{#each scenarioBranches as branch (branch)}
				<button
					type="button"
					class={`branch-btn${selectedBranch === branch ? ' active' : ''}`}
					aria-pressed={selectedBranch === branch}
					disabled={!branchAvailable(branch) && selectedBranch !== branch}
					onclick={() => switchBranch(branch)}
				>
					{branch}
				</button>
			{/each}
		</div>

		<div class="side-label runs-label">
			<span>{t('executions')} <span class="count">{runRows.length}</span></span>
			<div class="run-actions">
				<button
					class="fork-open"
					type="button"
					disabled={!canFork}
					title={!canFork ? t('forkNeedsPair') : undefined}
					onclick={openFork}
				>
					{t('forkRun')}
				</button>
				<button
					class="intervene-open"
					type="button"
					disabled={!canIntervene}
					title={!canIntervene ? t('interventionNeedsPair') : undefined}
					onclick={openIntervention}
				>
					{t('interveneRun')}
				</button>
			</div>
		</div>
		<div class="runs-list">
			{#each runRows as row (row.run.spec.runId)}
				<button
					class={`run${row.selected ? ' selected' : ''}`}
					type="button"
					title={row.run.spec.runId}
					aria-pressed={row.selected}
					onclick={() => selectRun(row.run.spec)}
				>
					<span class={`run-dot ${row.run.spec.engine === 'python' ? 'p' : 'r'}`}></span>
					<span class="run-text">
						<b>{row.run.spec.branch} · {engineLabel(row.run.spec.engine)}</b>
						<em title={row.run.spec.runId}>
							{row.run.spec.runId}{row.run.state.intervention ? ` · ${t('interventionBadge')}` : ''}
						</em>
					</span>
					<span class="run-tag">{row.run.state.current_tick}/{row.run.state.last_tick}</span>
				</button>
			{/each}
		</div>

		<div class="side-label env-label">{t('environment')}</div>
		<div class="kv"><span>{t('motorLabel')}</span><b>{t('motorValue')}</b></div>
		<div class="kv">
			<span>{t('modeLabel')}</span><b>{mode === 'live' ? t('liveMode') : t('modeReplay')}</b>
		</div>
		<div class="kv"><span>{t('policyLabel')}</span><b>{t('policyValue')}</b></div>

		<div class="side-bottom">
			<div class="digest-box">
				<div class="side-label">{t('checkpointTick', { tick: tickValue })}</div>
				<code>sha256:{digestShort}</code>
				<div
					class={`digest-status ${digestStatus === 'ok' ? 'ok' : digestStatus === 'warn' ? 'warn' : 'missing'}`}
				>
					<i></i>{t(digestStatusKey)}
				</div>
			</div>
			{#if selectedScenario.spatial}
				<a class="jump-btn" href={jandaiaHref}>
					{t('openJandaia')}
					<svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden="true">
						<path
							d="M2 7h10M8 3l4 4-4 4"
							stroke="currentColor"
							stroke-width="1.7"
							stroke-linecap="round"
							stroke-linejoin="round"
						/>
					</svg>
				</a>
			{:else if selectedScenario.id === 'quay-days' || selectedScenario.id === 'footbridge'}
				<a class="jump-btn" href={worldHref}>
					{t('openWorld')}
					<svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden="true">
						<path
							d="M2 7h10M8 3l4 4-4 4"
							stroke="currentColor"
							stroke-width="1.7"
							stroke-linecap="round"
							stroke-linejoin="round"
						/>
					</svg>
				</a>
			{:else}
				<div class="non-spatial-note">{t('nonSpatialExperiment')}</div>
			{/if}
		</div>
	</aside>

	<div class="main-col">
		<header class="topbar">
			<div class="crumbs">
				<span>{t('experiments')}</span><i>/</i><b>{scenarioName}</b><i>/</i><span>
					{t('compareBreadcrumb')}
				</span>
			</div>
			<div class="top-actions">
				<div class="mode-seg" role="group" aria-label={t('modeLabel')}>
					<button
						type="button"
						class={mode === 'replay' ? 'active' : ''}
						aria-pressed={mode === 'replay'}
						onclick={() => toggleMode('replay')}
					>
						{t('replay')}
					</button>
					<button
						type="button"
						class={mode === 'live' ? 'active' : ''}
						aria-pressed={mode === 'live'}
						onclick={() => toggleMode('live')}
					>
						{t('liveMode')}
					</button>
				</div>
				{#if mode === 'live'}
					<div
						class={`ws-chip ${streamStatus === 'connected' ? 'on' : 'off'}`}
						title={wsLabel}
						aria-label={wsLabel}
					>
						<i aria-hidden="true"></i>
						<span class="ws-text">{wsLabel}</span>
					</div>
				{/if}
				<a class="lang-btn ghost-btn" href={languageHref} aria-label={t('switchLang')}>
					{t('langButton')}
				</a>
				<AuthChip {locale} />
				<a class="ghost-btn" href={pairedHref}>{t('pairOpen')}</a>
				<button class="ghost-btn" type="button" disabled={!selectedCheckpoint} onclick={exportJson}>
					{t('labExport')}
				</button>
				<button class="ghost-btn" type="button" onclick={() => void load()}>
					{t('labRefresh')}
				</button>
				<button class="primary-btn" type="button" disabled={creatingLive} onclick={openNewRun}>
					{t('newLiveRun')}
				</button>
			</div>
		</header>

		<main>
			{#if status === 'loading'}
				<div class="state-panel panel" role="status" aria-live="polite">
					<span class="spinner" aria-hidden="true"></span>
					<p>{t('loadingRun')}</p>
				</div>
			{:else if status === 'error'}
				<div class="state-panel panel" role="alert">
					<div class="eyebrow">{t('appTitleLab')}</div>
					<h1>{t('engineUnavailableTitle')}</h1>
					<p>
						{t('engineUnavailableBody', {
							engine:
								engineErrors.map((item) => engineLabel(item.engine)).join(', ') ||
								engineLabel(engine)
						})}
					</p>
					<button class="primary-btn" type="button" onclick={() => void load()}>
						{t('retry')}
					</button>
				</div>
			{:else if status === 'empty'}
				<div class="state-panel panel">
					<div class="eyebrow">{t('appTitleLab')}</div>
					<h1>{t('noRunTitle')}</h1>
					<p>{t('noRunBody')}</p>
					{#if prepError}
						<p class="state-error" role="alert">{t('prepareError', { message: prepError })}</p>
					{/if}
					<button
						class="primary-btn"
						type="button"
						disabled={preparing}
						onclick={() => void prepareDemo()}
					>
						{preparing ? t('preparingDemo') : t('prepareDemo')}
					</button>
				</div>
			{:else if selectedLoad && selectedState && view}
				{#if engineErrors.length > 0}
					<div class="alert" role="alert">
						<span>
							{t('partialData', {
								engine: engineErrors.map((item) => engineLabel(item.engine)).join(', ')
							})}
						</span>
						<button class="alert-btn" type="button" onclick={() => void load()}>
							{t('retry')}
						</button>
					</div>
				{/if}
				{#if actionError}
					<div class="alert" role="alert">
						<span>{actionError}</span>
					</div>
				{/if}

				<div class="main-head">
					<div>
						<div class="eyebrow">
							{scenarioName} · {t('compareEyebrow', { branch: selectedBranch })}
						</div>
						<h1>Python <span>×</span> Rust</h1>
						<p class="sub">{t('compareSubtitle', { ticks: selectedState.last_tick + 1 })}</p>
						{#if selectedState.parent_run_id}
							<div class="lineage-chip">
								{t('forkLineage', {
									parent: selectedState.parent_run_id,
									tick: selectedState.fork_tick ?? '—'
								})}
							</div>
						{/if}
						{#if !selectedScenario.spatial}
							<div class="lineage-chip non-spatial">{t('nonSpatialExperiment')}</div>
						{/if}
					</div>
					<div class="head-side">
						<div class="advance-group" role="group" aria-label={t('playbackGroup')}>
							<button
								class={`advance-btn play-toggle${autoplaying ? ' active' : ''}`}
								type="button"
								disabled={advanceTargets.length === 0}
								title={advanceTargets.length === 0
									? t('runCompleteHint')
									: autoplaying
										? t('pause')
										: t('play')}
								aria-label={autoplaying ? t('pause') : t('play')}
								aria-pressed={autoplaying}
								onclick={toggleAutoplay}
							>
								{#if autoplaying}
									<svg width="12" height="12" viewBox="0 0 14 14" aria-hidden="true">
										<rect x="3" y="2" width="3" height="10" rx="0.6" fill="currentColor" />
										<rect x="8" y="2" width="3" height="10" rx="0.6" fill="currentColor" />
									</svg>
								{:else}
									<svg width="12" height="12" viewBox="0 0 14 14" aria-hidden="true">
										<path d="M3.5 2.2 11.4 7l-7.9 4.8V2.2Z" fill="currentColor" />
									</svg>
								{/if}
							</button>
							<button
								class="advance-btn"
								type="button"
								disabled={advancing || advanceTargets.length === 0}
								title={advanceTargets.length === 0 ? t('runCompleteHint') : undefined}
								onclick={() => void advanceBy(false)}
							>
								{advanceTickLabel}
							</button>
							<button
								class="advance-btn"
								type="button"
								disabled={advancing || advanceTargets.length === 0}
								title={advanceTargets.length === 0 ? t('runCompleteHint') : undefined}
								onclick={() => void advanceBy(true)}
							>
								{t('advanceToEnd')}
							</button>
							<div class="speed-group" role="group" aria-label={t('playbackGroup')}>
								{#each speeds as speed (speed)}
									<button
										class={`speed-btn${autoplaySpeed === speed ? ' active' : ''}`}
										type="button"
										disabled={advanceTargets.length === 0}
										aria-label={t('speedAria', { speed })}
										aria-pressed={autoplaySpeed === speed}
										onclick={() => (autoplaySpeed = speed)}
									>
										{speed}×
									</button>
								{/each}
							</div>
							<button
								class={`advance-btn event-toggle${stopAtNextEvent ? ' active' : ''}`}
								type="button"
								disabled={advanceTargets.length === 0}
								title={t('stopAtEventTitle')}
								aria-pressed={stopAtNextEvent}
								onclick={() => (stopAtNextEvent = !stopAtNextEvent)}
							>
								{t('stopAtEvent')}
							</button>
						</div>
						{#if isDesynced && laggingEngine}
							<div class="ok-chip warn">
								{t('pairLagging', { engine: engineLabel(laggingEngine), tick: laggingTick })}
							</div>
						{:else if divergenceCount > 0}
							<div class="ok-chip warn">
								{t(divergenceCount === 1 ? 'divergenceOne' : 'divergenceMany', {
									count: divergenceCount
								})}
							</div>
						{:else if engineErrors.length > 0}
							<div class="ok-chip warn">
								{t('engineUnavailableShort', {
									engine: engineErrors.map((item) => engineLabel(item.engine)).join(', ')
								})}
							</div>
						{:else if !comparedAll}
							<div class="ok-chip warn">{t('awaitingPair')}</div>
						{:else}
							<div class="ok-chip ok">
								<svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true">
									<path
										d="M2.2 6.3 4.8 8.9 9.8 3.4"
										stroke="currentColor"
										stroke-width="1.9"
										stroke-linecap="round"
										stroke-linejoin="round"
									/>
								</svg>
								{t('divergencesZero')}
							</div>
						{/if}
						<div class="meta-chip"><i class="dot-p"></i>Python <i class="dot-r"></i>Rust</div>
					</div>
				</div>

				<section class="panel timeline-panel">
					<div class="panel-head">
						<div class="panel-title">{t('timelineTitle')}</div>
						<div class="panel-legend">
							<span><i class="dot-p"></i>{t('legendPython')}</span>
							<span><i class="dot-r"></i>{t('legendRust')}</span>
							<span class="muted">
								{t(selectedState.current_tick + 1 === 1 ? 'checkpointOne' : 'checkpointsCount', {
									count: selectedState.current_tick + 1
								})}
							</span>
						</div>
					</div>
					<div
						class={['tl-scroll', { long: longTimeline }]}
						style:--ticks={tickCells.length}
						style:--visible-ticks={visibleTicks}
						bind:clientWidth={timelineWidth}
						bind:this={timelineScroll}
					>
						<div class="tl-inner">
							<div class="tl-row">
								<div class="tl-axis-label"></div>
								<div class="axis">
									{#each tickCells as cell (cell.tick)}
										<span class={`tick-num${cell.selected ? ' sel' : ''}`}>{cell.tick}</span>
									{/each}
								</div>
							</div>
							{#each lanes as lane (lane.engine)}
								<div class="tl-row">
									<div class="engine-cell">
										<i class={`dot-${lane.engine === 'python' ? 'p' : 'r'}`}></i>
										{engineLabel(lane.engine)}
										<em>{lane.engine === 'python' ? 'LangGraph' : 'Rig'}</em>
										{#if lane.run?.state}
											<span class="engine-tick">t{lane.run.state.current_tick}</span>
										{/if}
									</div>
									<div class="lane">
										{#each tickCells as cell (cell.tick)}
											<button
												type="button"
												class={`cell${cell.selected ? ' sel' : ''}`}
												disabled={cell.tick > selectedState.current_tick || !lane.run?.state}
												aria-label={`${engineLabel(lane.engine)} · ${t('tickAria', { tick: cell.tick })}`}
												aria-pressed={cell.selected}
												onclick={() => selectTick(cell.tick)}
											>
												<i class="chk"></i>
												{#if cell.eventLabel && lane.run?.state && cell.tick <= lane.run.state.current_tick}
													<i
														class={`ev ${lane.engine === 'python' ? 'p' : 'r'}${cell.tick === selectedState.last_tick ? ' last' : ''}`}
													></i>
												{/if}
											</button>
										{/each}
									</div>
								</div>
							{/each}
							<div class="events-row">
								<div class="events-label">{t('eventsLabel')}</div>
								<div class="events-grid">
									{#each tickCells as cell (cell.tick)}
										<span
											class={`evlabel${cell.selected ? ' sel' : ''}`}
											title={cell.eventLabel ?? undefined}
										>
											{cell.eventLabel ?? ''}
										</span>
									{/each}
								</div>
							</div>
						</div>
					</div>
				</section>

				<div class="detail-grid">
					<section class="panel detail-card dialogue-card">
						<div class="panel-head">
							<div class="eyebrow">
								{t('tickChip', { tick: tickValue })} · {selectedResident.name}
							</div>
							{#if view.headline.kind === 'dialogue'}
								<span class="mini-chip ok">
									<svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true">
										<path
											d="M2.2 6.3 4.8 8.9 9.8 3.4"
											stroke="currentColor"
											stroke-width="1.9"
											stroke-linecap="round"
											stroke-linejoin="round"
										/>
									</svg>
									{t('autoReply')}
								</span>
							{:else if view.headline.kind === 'memory'}
								<span class="mini-chip">{t('memoryChip')}</span>
							{/if}
						</div>

						<div class="resident-tabs" role="group" aria-label={t('residentFocus')}>
							{#each agentList as resident (resident.id)}
								<button
									type="button"
									class={`resident-tab${resident.id === effectiveResidentId ? ' active' : ''}`}
									aria-pressed={resident.id === effectiveResidentId}
									onclick={() => (residentId = resident.id)}
								>
									<img src={resident.avatar} alt="" width="20" height="20" />
									{resident.name}
								</button>
							{/each}
						</div>

						<div class="quote-block">
							<div class="eyebrow quote-eyebrow">{headlineEyebrow}</div>
							<blockquote class={view.headline.kind === 'empty' ? 'empty-copy' : undefined}>
								{headlineText}
							</blockquote>
							{#if attribution}
								<div class="quote-attr">{attribution}</div>
							{/if}
							<div class="quote-chips">
								{#if view.headline.kind === 'dialogue'}
									<span class="chip-label">{t('streamEntryDialogue')}</span>
									<code>{view.headline.dialogueId}</code>
								{:else if view.headline.kind === 'memory'}
									<span class="chip-label">{t('memoryChip')}</span>
									<code>{view.headline.memoryId}</code>
								{/if}
								{#if view.belief.evidence}
									<span class="chip-label">{t('evidenceLabel')}</span>
									<code>{view.belief.evidence}</code>
								{/if}
							</div>
						</div>

						<div class="rule"></div>

						<div class="split">
							<div class="sub-col">
								<div class="mini-label">{t('beliefTitle')}</div>
								<div class="belief-line">
									<span class={`belief-chip ${beliefTone}`}>
										{#if view.belief.value === 'paid'}
											<svg
												width="12"
												height="12"
												viewBox="0 0 12 12"
												fill="none"
												aria-hidden="true"
											>
												<path
													d="M2.2 6.3 4.8 8.9 9.8 3.4"
													stroke="currentColor"
													stroke-width="1.9"
													stroke-linecap="round"
													stroke-linejoin="round"
												/>
											</svg>
										{/if}
										{t(beliefKey(view.belief.value))}
									</span>
									{#if view.belief.value !== 'none' && view.belief.confidence !== null}
										<span class="conf">
											{t('confidenceLabel')}
											{view.belief.confidence.toFixed(2)}
										</span>
									{/if}
								</div>
								{#if view.belief.source}
									<div class="source-line">
										{t('sourceLabel')} <b>{t(provenanceKey(view.belief.source))}</b>
									</div>
								{/if}
								<div class="mini-label mem-title">
									{t('memoriesTitle')} · {selectedResident.name}
								</div>
								{#if view.memories.length > 0}
									{#each view.memories.slice(0, 2) as memory (memory.id)}
										<div class="mem-line">
											<code>{memory.id}</code><span>{t(provenanceKey(memory.provenance))}</span>
										</div>
									{/each}
								{:else}
									<p class="empty-inline">{t('noMemories')}</p>
								{/if}
							</div>
							<div class="sub-col">
								<div class="mini-label">
									{t('relationTitle', { name: view.relationship.targetName })}
								</div>
								{#if metrics.length > 0}
									<div class="metrics">
										{#each metrics as metric (metric.label)}
											<div class="metric">
												<div class="mlabel">
													<span>{metric.label}</span>
													<b>{formatValue(metric.value)}</b>
												</div>
												<div class="track">
													<i
														class={metric.value < 0 ? 'negative' : undefined}
														style={`width:${widthFor(metric.value)}`}
													></i>
												</div>
											</div>
										{/each}
									</div>
								{:else}
									<p class="empty-inline">{t('relationEmpty')}</p>
								{/if}
							</div>
						</div>

						{#if view.headline.kind === 'dialogue'}
							<div class="chain">
								<div class="chain-item">
									<span class="mini-label">{t('chainEvidence')}</span>
									<code>{view.belief.evidence ?? '—'}</code>
								</div>
								<i class="chain-arrow">→</i>
								<div class="chain-item">
									<span class="mini-label">{t('chainBelief')}</span>
									<code>
										{view.belief.value === 'none'
											? '—'
											: `${t(beliefKey(view.belief.value))} · ${view.belief.confidence?.toFixed(2) ?? '—'}`}
									</code>
								</div>
								<i class="chain-arrow">→</i>
								<div class="chain-item">
									<span class="mini-label">{t('chainDialogue')}</span>
									<code>{view.headline.dialogueId}</code>
								</div>
								<i class="chain-arrow">→</i>
								<div class="chain-item">
									<span class="mini-label">{t('chainAction')}</span>
									<code>
										{view.headline.action} · {t('tokensCount', { count: view.headline.tokens })}
									</code>
								</div>
							</div>
						{/if}

						<div class="card-foot">
							<span><em>{t('cardPolicy')}</em>{t('policyValue')}</span>
							<span>
								<em>{t('cardTokens')}</em>{view.headline.kind === 'dialogue'
									? t('tokensCount', { count: view.headline.tokens })
									: '—'}
							</span>
							<span><em>{t('cardCheckpoint')}</em>{t('tickChip', { tick: tickValue })}</span>
						</div>
					</section>

					<section class="panel detail-card runs-card">
						<div class="panel-head">
							<div class="panel-title">{t('executions')}</div>
							<div class="panel-meta">{t('runsMeta', { count: runRows.length })}</div>
						</div>
						<div class="table-wrap">
							<div class="table">
								<div class="thead">
									<span>{t('colRun')}</span><span>{t('colEngine')}</span><span>
										{t('colBranch')}
									</span><span>{t('colTicks')}</span><span>{t('colStatus')}</span>
								</div>
								{#each runRows as row (row.run.spec.runId)}
									<button
										type="button"
										class={`trow${row.selected ? ' sel' : ''}`}
										title={row.run.spec.runId}
										aria-pressed={row.selected}
										onclick={() => selectRun(row.run.spec)}
									>
										<span class="run-id" title={row.run.spec.runId}>{row.run.spec.runId}</span>
										<span class="eng">
											<i class={`dot-${row.run.spec.engine === 'python' ? 'p' : 'r'}`}
											></i>{engineLabel(row.run.spec.engine)}
										</span>
										<span>{row.run.spec.branch}</span>
										<span>{row.run.state.current_tick}/{row.run.state.last_tick}</span>
										<span><span class={`st ${row.statusTone}`}>{t(row.statusKey)}</span></span>
									</button>
								{/each}
							</div>
						</div>
						<div class="feed-label">
							<div class="mini-label">{t('streamTitle')}</div>
							<em
								title={mode === 'live' ? wsLabel : 'HTTP'}
								class={mode === 'live' && streamStatus === 'connected' ? 'feed-on' : 'feed-off'}
							>
								{mode === 'live' ? 'WebSocket' : 'HTTP'}
							</em>
						</div>
						<div class="feed">
							{#each feedEntries as entry (entry.seq)}
								<div class="feed-row">
									<span class="seq">#{String(entry.seq).padStart(2, '0')}</span>
									<span class="tk">t{String(entry.tick).padStart(2, '0')}</span>
									<span class="kind">{entryKindLabel(entry.kind)}</span>
									<span class="detail">{entryDetail(entry)}</span>
								</div>
							{/each}
							{#if feedEntries.length === 0}
								<p class="empty-inline">{t('noRecords')}</p>
							{/if}
						</div>
						<div class="card-foot">
							<span><em>{t('branchLabel')}</em>{selectedBranch}</span>
							<span><em>{t('divergencesLabel')}</em>{divergenceCount}</span>
							<span><em>{t('digestLabel')}</em>{t(digestStatusKey)}</span>
						</div>
					</section>
				</div>
				{#if snapshot}
					<section class="panel detail-card society-card" aria-labelledby="society-title">
						<div class="panel-head">
							<div class="panel-title" id="society-title">{t('societyTitle')}</div>
							<div class="panel-meta">{t('societyMeta', { tick: tickValue })}</div>
						</div>
						{#if selectedState.intervention}
							<p class="society-intervention" role="status">
								{t('interventionLabel', {
									id: selectedState.intervention.id,
									actor: selectedState.intervention.actor,
									origin: selectedState.intervention.origin,
									tick: interventionTicksText(selectedState.intervention)
								})}
								· {t('interventionEventsCount', {
									count: interventionEventsOf(selectedState.intervention).length,
									ticks: interventionTicksText(selectedState.intervention)
								})}
							</p>
						{/if}
						<div class="society-grid">
							<div>
								<div class="mini-label">{t('jobsLabel')}</div>
								{#if (snapshot.jobs ?? []).length > 0}
									{#each snapshot.jobs ?? [] as job (job.job_id)}
										<div class="society-row">
											<code>{job.job_id}</code>
											<span>
												{t('jobLine', {
													employer: agentName(job.employer_id),
													employee: agentName(job.employee_id),
													wage: job.wage,
													period: job.pay_every
												})}
											</span>
											<em>{t(jobStatusKey(job.status))}</em>
										</div>
									{/each}
								{:else}
									<p class="empty-inline">{t('noJobs')}</p>
								{/if}
							</div>
							<div>
								<div class="mini-label">{t('propertiesLabel')}</div>
								{#if (snapshot.properties ?? []).length > 0}
									{#each snapshot.properties ?? [] as property (property.property_id)}
										<div class="society-row">
											<code>{property.property_id}</code>
											<span>
												{t('propertyLine', {
													title: property.title,
													owner: agentName(property.owner_id)
												})}
											</span>
											{#if (property.rent ?? 0) > 0 || property.tenant_id}
												<em>
													{property.tenant_id
														? t('propertyLease', {
																rent: property.rent ?? 0,
																period: property.rent_every ?? 1,
																tenant: agentName(property.tenant_id)
															})
														: t('propertyRentVacant', {
																rent: property.rent ?? 0,
																period: property.rent_every ?? 1
															})}
												</em>
											{/if}
										</div>
									{/each}
								{:else}
									<p class="empty-inline">{t('noProperties')}</p>
								{/if}
							</div>
							<div>
								<div class="mini-label">{t('marketLabel')}</div>
								{#if (snapshot.market ?? []).length > 0}
									{#each snapshot.market ?? [] as good (good.good_id)}
										<div class="society-row">
											<code>{good.good_id}</code>
											<span>{t('marketLine', { good: good.good_id, price: good.price })}</span>
										</div>
									{/each}
								{:else}
									<p class="empty-inline">{t('noMarket')}</p>
								{/if}
							</div>
							<div>
								<div class="mini-label">{t('slotsLabel')}</div>
								{#if (snapshot.slots ?? []).length > 0}
									{#each snapshot.slots ?? [] as slot (slot.agent_id)}
										<div class="society-row">
											<code>{slot.agent_id}</code>
											<span>{slot.controller}</span>
											<em>{t('tickChip', { tick: slot.claimed_tick })}</em>
										</div>
									{/each}
								{:else}
									<p class="empty-inline">{t('noSlots')}</p>
								{/if}
							</div>
						</div>
					</section>
					{#if subsystemPanels.length > 0}
						<SubsystemPanel
							panels={subsystemPanels}
							inactive={inactiveAtTick}
							tick={tickValue}
							{t}
						/>
					{/if}
					<MemorySearchPanel
						engine={selectedSpec.engine}
						runId={selectedSpec.runId}
						agentId={effectiveResidentId}
						agentName={selectedResident.name}
						tick={tickValue}
						ticksPerDay={selectedState.ticks_per_day}
						{t}
					/>
					<ModelBudgetPanel
						engine={selectedSpec.engine}
						runId={selectedSpec.runId}
						currentTick={selectedState.current_tick}
						names={Object.fromEntries(agentList.map((agent) => [agent.id, agent.name]))}
						{t}
					/>
				{/if}
			{/if}
		</main>
	</div>

	{#if forkOpen && selectedState}
		<div class="modal-backdrop">
			<div
				class="fork-modal panel"
				role="dialog"
				aria-modal="true"
				aria-labelledby="fork-title"
				bind:this={forkDialog}
				tabindex="-1"
			>
				<div class="fork-head">
					<div>
						<div class="eyebrow">{t('forkEyebrow')}</div>
						<h2 id="fork-title">{t('forkTitle')}</h2>
					</div>
					<button
						class="modal-close"
						type="button"
						aria-label={t('cancel')}
						disabled={forking}
						onclick={closeFork}
					>
						×
					</button>
				</div>
				<p class="fork-copy">
					{t('forkDescription', { branch: forkBranch, max: selectedState.current_tick })}
				</p>
				<div class="fork-field" id="fork-branch-label">{t('forkBranchLabel')}</div>
				<div class="branch-options" role="group" aria-labelledby="fork-branch-label">
					{#each scenarioBranches as branch (branch)}
						<button
							type="button"
							class={`ghost-btn branch-option${forkBranch === branch ? ' active' : ''}`}
							aria-pressed={forkBranch === branch}
							disabled={forking}
							onclick={() => (forkBranch = branch)}
						>
							{branch}
						</button>
					{/each}
				</div>
				<p class="fork-branch-hint">
					{forkBranch === selectedBranch
						? t('forkBranchSame', { branch: forkBranch })
						: t('forkBranchSwitch', {
								from: selectedBranch,
								to: forkBranch,
								tick: forkTickInput
							})}
				</p>
				<label class="fork-field" for="fork-tick">{t('forkTickLabel')}</label>
				<div class="fork-input-row">
					<input
						id="fork-tick"
						class="fork-input"
						type="number"
						min="0"
						max={selectedState.current_tick}
						step="1"
						bind:value={forkTickInput}
					/>
					<span class="fork-range">0–{selectedState.current_tick}</span>
				</div>
				<p class="fork-hint">
					{forkTickValid
						? t('forkTickHint', { tick: forkTickInput })
						: t('forkInvalidTick', { max: selectedState.current_tick })}
				</p>
				{#if forkError}
					<p class="state-error" role="alert">{forkError}</p>
				{/if}
				<div class="fork-actions">
					<button class="ghost-btn" type="button" disabled={forking} onclick={closeFork}>
						{t('cancel')}
					</button>
					<button
						class="primary-btn"
						type="button"
						disabled={forking || !forkTickValid}
						onclick={() => void submitFork()}
					>
						{forking ? t('forking') : t('createFork')}
					</button>
				</div>
			</div>
		</div>
	{/if}

	{#if interventionOpen && selectedState}
		<div class="modal-backdrop">
			<div
				class="fork-modal intervention-modal panel"
				role="dialog"
				aria-modal="true"
				aria-labelledby="intervention-title"
				bind:this={interventionDialog}
				tabindex="-1"
			>
				<div class="fork-head">
					<div>
						<div class="eyebrow">{t('interventionEyebrow')}</div>
						<h2 id="intervention-title">{t('interventionTitle')}</h2>
					</div>
					<button
						class="modal-close"
						type="button"
						aria-label={t('cancel')}
						disabled={intervening}
						onclick={closeIntervention}
					>
						✕
					</button>
				</div>
				<p class="fork-copy">{t('interventionDescription')}</p>
				<div class="fork-field" id="intervention-branch-label">{t('interventionBranchLabel')}</div>
				<div class="branch-options" role="group" aria-labelledby="intervention-branch-label">
					{#each scenarioBranches as branch (branch)}
						<button
							class={`ghost-btn branch-option${interventionBranch === branch ? ' active' : ''}`}
							type="button"
							aria-pressed={interventionBranch === branch}
							disabled={intervening}
							onclick={() => (interventionBranch = branch)}
						>
							{branch}
						</button>
					{/each}
				</div>
				<div class="fork-input-row">
					<div>
						<label class="fork-field" for="intervention-fork-tick">
							{t('interventionForkTickLabel')}
						</label>
						<input
							id="intervention-fork-tick"
							class="fork-input"
							type="number"
							min="0"
							max={selectedState.current_tick}
							step="1"
							disabled={intervening}
							bind:value={interventionTick}
						/>
					</div>
					<div>
						<label class="fork-field" for="intervention-event-tick">
							{t('interventionEventTickLabel')}
						</label>
						<input
							id="intervention-event-tick"
							class="fork-input"
							type="number"
							min="1"
							max={selectedState.last_tick}
							step="1"
							disabled={intervening}
							bind:value={interventionEventTick}
						/>
					</div>
				</div>
				{#if !interventionTickValid}
					<p class="state-error" role="alert">
						{t('forkInvalidTick', { max: selectedState.current_tick })}
					</p>
				{/if}
				<div class="fork-input-row">
					<div>
						<label class="fork-field" for="intervention-actor">{t('interventionActorLabel')}</label>
						<input
							id="intervention-actor"
							class="fork-input"
							type="text"
							disabled={intervening}
							bind:value={interventionActor}
						/>
					</div>
					<div>
						<label class="fork-field" for="intervention-origin">
							{t('interventionOriginLabel')}
						</label>
						<input
							id="intervention-origin"
							class="fork-input"
							type="text"
							disabled={intervening}
							bind:value={interventionOrigin}
						/>
					</div>
				</div>
				<div class="fork-input-row">
					<div>
						<label class="fork-field" for="intervention-event-id">
							{t('interventionEventIdLabel')}
						</label>
						<input
							id="intervention-event-id"
							class="fork-input"
							type="text"
							disabled={intervening}
							bind:value={interventionEventId}
						/>
					</div>
					<div>
						<label class="fork-field" for="intervention-kind">{t('interventionKindLabel')}</label>
						<select
							id="intervention-kind"
							class="fork-input"
							disabled={intervening}
							bind:value={interventionKind}
						>
							{#each interventionKinds as kind (kind)}
								<option value={kind}>{interventionKindLabel(kind)}</option>
							{/each}
						</select>
					</div>
				</div>
				{#if interventionKind === 'observation' || interventionKind === 'message'}
					{#if interventionKind === 'message'}
						<label class="fork-field" for="iv-speaker">{t('ivSpeakerLabel')}</label>
						<input
							id="iv-speaker"
							class="fork-input"
							type="text"
							disabled={intervening}
							bind:value={ivSpeaker}
						/>
					{/if}
					<label class="fork-field" for="iv-text">{t('ivTextLabel')}</label>
					<textarea
						id="iv-text"
						class="fork-input"
						rows="2"
						disabled={intervening}
						bind:value={ivText}></textarea>
				{:else if interventionKind === 'lend' || interventionKind === 'sell_property'}
					{#if interventionKind === 'sell_property'}
						<label class="fork-field" for="iv-property">{t('ivPropertyIdLabel')}</label>
						<input
							id="iv-property"
							class="fork-input"
							type="text"
							disabled={intervening}
							bind:value={ivPropertyId}
						/>
					{/if}
					<div class="fork-input-row">
						<div>
							<label class="fork-field" for="iv-from">{t('ivFromLabel')}</label>
							<input
								id="iv-from"
								class="fork-input"
								type="text"
								disabled={intervening}
								bind:value={ivFrom}
							/>
						</div>
						<div>
							<label class="fork-field" for="iv-to">{t('ivToLabel')}</label>
							<input
								id="iv-to"
								class="fork-input"
								type="text"
								disabled={intervening}
								bind:value={ivTo}
							/>
						</div>
					</div>
					{#if interventionKind === 'lend'}
						<div class="fork-input-row">
							<div>
								<label class="fork-field" for="iv-amount">{t('ivAmountLabel')}</label>
								<input
									id="iv-amount"
									class="fork-input"
									type="number"
									min="1"
									step="1"
									disabled={intervening}
									bind:value={ivAmount}
								/>
							</div>
							<div>
								<label class="fork-field" for="iv-due">{t('ivDueTickLabel')}</label>
								<input
									id="iv-due"
									class="fork-input"
									type="number"
									min="0"
									step="1"
									disabled={intervening}
									bind:value={ivDueTick}
								/>
							</div>
						</div>
					{:else}
						<label class="fork-field" for="iv-price">{t('ivPriceLabel')}</label>
						<input
							id="iv-price"
							class="fork-input"
							type="number"
							min="0"
							step="1"
							disabled={intervening}
							bind:value={ivPrice}
						/>
					{/if}
				{:else if interventionKind === 'repay' || interventionKind === 'overdue'}
					<label class="fork-field" for="iv-loan">{t('ivLoanIdLabel')}</label>
					<input
						id="iv-loan"
						class="fork-input"
						type="text"
						disabled={intervening}
						bind:value={ivLoanId}
					/>
					{#if interventionKind === 'repay'}
						<label class="fork-field" for="iv-amount">{t('ivAmountLabel')}</label>
						<input
							id="iv-amount"
							class="fork-input"
							type="number"
							min="1"
							step="1"
							disabled={intervening}
							bind:value={ivAmount}
						/>
					{/if}
				{:else if interventionKind === 'hire'}
					<div class="fork-input-row">
						<div>
							<label class="fork-field" for="iv-from">{t('ivFromLabel')}</label>
							<input
								id="iv-from"
								class="fork-input"
								type="text"
								disabled={intervening}
								bind:value={ivFrom}
							/>
						</div>
						<div>
							<label class="fork-field" for="iv-to">{t('ivToLabel')}</label>
							<input
								id="iv-to"
								class="fork-input"
								type="text"
								disabled={intervening}
								bind:value={ivTo}
							/>
						</div>
					</div>
					<div class="fork-input-row">
						<div>
							<label class="fork-field" for="iv-job">{t('ivJobIdLabel')}</label>
							<input
								id="iv-job"
								class="fork-input"
								type="text"
								disabled={intervening}
								bind:value={ivJobId}
							/>
						</div>
						<div>
							<label class="fork-field" for="iv-wage">{t('ivWageLabel')}</label>
							<input
								id="iv-wage"
								class="fork-input"
								type="number"
								min="1"
								step="1"
								disabled={intervening}
								bind:value={ivWage}
							/>
						</div>
						<div>
							<label class="fork-field" for="iv-period">{t('ivPayEveryLabel')}</label>
							<input
								id="iv-period"
								class="fork-input"
								type="number"
								min="1"
								step="1"
								disabled={intervening}
								bind:value={ivPayEvery}
							/>
						</div>
					</div>
				{:else if interventionKind === 'fire'}
					<label class="fork-field" for="iv-job">{t('ivJobIdLabel')}</label>
					<input
						id="iv-job"
						class="fork-input"
						type="text"
						disabled={intervening}
						bind:value={ivJobId}
					/>
				{:else if interventionKind === 'lease'}
					<label class="fork-field" for="iv-property">{t('ivPropertyIdLabel')}</label>
					<input
						id="iv-property"
						class="fork-input"
						type="text"
						disabled={intervening}
						bind:value={ivPropertyId}
					/>
					<div class="fork-input-row">
						<div>
							<label class="fork-field" for="iv-from">{t('ivFromLabel')}</label>
							<input
								id="iv-from"
								class="fork-input"
								type="text"
								disabled={intervening}
								bind:value={ivFrom}
							/>
						</div>
						<div>
							<label class="fork-field" for="iv-to">{t('ivToLabel')}</label>
							<input
								id="iv-to"
								class="fork-input"
								type="text"
								disabled={intervening}
								bind:value={ivTo}
							/>
						</div>
					</div>
				{:else if interventionKind === 'price'}
					<div class="fork-input-row">
						<div>
							<label class="fork-field" for="iv-good">{t('ivGoodLabel')}</label>
							<input
								id="iv-good"
								class="fork-input"
								type="text"
								disabled={intervening}
								bind:value={ivGoodId}
							/>
						</div>
						<div>
							<label class="fork-field" for="iv-price">{t('ivPriceLabel')}</label>
							<input
								id="iv-price"
								class="fork-input"
								type="number"
								min="0"
								step="1"
								disabled={intervening}
								bind:value={ivPrice}
							/>
						</div>
					</div>
				{:else if interventionKind === 'trade'}
					<div class="fork-input-row">
						<div>
							<label class="fork-field" for="iv-buyer">{t('ivBuyerLabel')}</label>
							<input
								id="iv-buyer"
								class="fork-input"
								type="text"
								disabled={intervening}
								bind:value={ivBuyer}
							/>
						</div>
						<div>
							<label class="fork-field" for="iv-seller">{t('ivSellerLabel')}</label>
							<input
								id="iv-seller"
								class="fork-input"
								type="text"
								disabled={intervening}
								bind:value={ivSeller}
							/>
						</div>
					</div>
					<div class="fork-input-row">
						<div>
							<label class="fork-field" for="iv-good">{t('ivGoodLabel')}</label>
							<input
								id="iv-good"
								class="fork-input"
								type="text"
								disabled={intervening}
								bind:value={ivGoodId}
							/>
						</div>
						<div>
							<label class="fork-field" for="iv-quantity">{t('ivQuantityLabel')}</label>
							<input
								id="iv-quantity"
								class="fork-input"
								type="number"
								min="1"
								step="1"
								disabled={intervening}
								bind:value={ivQuantity}
							/>
						</div>
					</div>
				{/if}
				{#if interventionEvents.length > 0}
					<div class="pending-events">
						<div class="mini-label">
							{t('interventionPendingLabel', { count: interventionEvents.length })}
						</div>
						{#each interventionEvents as pending, index (String(pending.id))}
							<div class="pending-row">
								<code>{String(pending.id)}</code>
								<span>{interventionKindLabel(String(pending.kind))}</span>
								<em>{t('tickChip', { tick: Number(pending.tick) })}</em>
								<button
									class="ghost-btn"
									type="button"
									disabled={intervening}
									onclick={() => removeInterventionEvent(index)}
								>
									{t('interventionRemoveEvent')}
								</button>
							</div>
						{/each}
					</div>
				{/if}
				{#if interventionError}
					<p class="state-error" role="alert">{interventionError}</p>
				{/if}
				<div class="fork-actions">
					<button
						class="ghost-btn"
						type="button"
						disabled={intervening || interventionEvents.length >= 20}
						onclick={addInterventionEvent}
					>
						{t('interventionAddEvent')}
					</button>
					<button
						class="ghost-btn"
						type="button"
						disabled={intervening}
						onclick={closeIntervention}
					>
						{t('cancel')}
					</button>
					<button
						class="primary-btn"
						type="button"
						disabled={intervening || !interventionTickValid}
						onclick={() => void submitIntervention()}
					>
						{intervening ? t('interventionCreating') : t('interventionCreate')}
					</button>
				</div>
			</div>
		</div>
	{/if}

	{#if newRunOpen}
		<div class="modal-backdrop">
			<div
				class="fork-modal new-run-modal panel"
				role="dialog"
				aria-modal="true"
				aria-labelledby="new-run-title"
				bind:this={newRunDialog}
				tabindex="-1"
			>
				<div class="fork-head">
					<div>
						<div class="eyebrow">{t('newRunScenarioLabel')}</div>
						<h2 id="new-run-title">{t('newRunTitle')}</h2>
					</div>
					<button
						class="modal-close"
						type="button"
						aria-label={t('cancel')}
						disabled={creatingLive}
						onclick={closeNewRun}
					>
						×
					</button>
				</div>
				<p class="fork-copy">{t('newRunDescription')}</p>
				<div class="fork-field" id="new-run-scenario-label">{t('newRunScenarioLabel')}</div>
				<div class="scenario-options" role="group" aria-labelledby="new-run-scenario-label">
					{#each Object.values(SCENARIOS) as scenario (scenario.id)}
						<button
							type="button"
							class={`scenario-option${newRunScenario === scenario.id ? ' active' : ''}`}
							aria-pressed={newRunScenario === scenario.id}
							disabled={creatingLive}
							onclick={() => selectNewRunScenario(scenario.id)}
						>
							<b>{t(scenario.nameKey)}</b>
							<em>
								{scenario.spatial ? t('scenarioSpatialTag') : t('scenarioNonSpatialTag')}
								{#if scenario.subsystems?.length}
									· {t('scenarioSubsystemsTag', { count: scenario.subsystems.length })}
								{/if}
							</em>
						</button>
					{/each}
				</div>
				<div class="fork-field" id="new-run-branch-label">{t('newRunBranchLabel')}</div>
				<div class="branch-options" role="group" aria-labelledby="new-run-branch-label">
					{#each scenarioSpec(newRunScenario).branches as branch (branch)}
						<button
							type="button"
							class={`ghost-btn branch-option${newRunBranch === branch ? ' active' : ''}`}
							aria-pressed={newRunBranch === branch}
							disabled={creatingLive}
							onclick={() => (newRunBranch = branch)}
						>
							{branch}
						</button>
					{/each}
				</div>
				{#if scenarioSpec(newRunScenario).subsystems?.length}
					<div class="fork-field" id="new-run-subsystems-label">{t('newRunSubsystemsLabel')}</div>
					<p class="fork-copy subsystem-hint">{t('newRunSubsystemsHint')}</p>
					<div class="branch-options" role="group" aria-labelledby="new-run-subsystems-label">
						{#each scenarioSpec(newRunScenario).subsystems ?? [] as name (name)}
							<button
								type="button"
								class={`ghost-btn branch-option subsystem-toggle${newRunDisabled.includes(name) ? '' : ' active'}`}
								aria-pressed={!newRunDisabled.includes(name)}
								data-subsystem={name}
								disabled={creatingLive}
								onclick={() => toggleNewRunSubsystem(name)}
							>
								{subsystemTitle(name)} ·
								{newRunDisabled.includes(name) ? t('subsystemDisabled') : t('subsystemEnabled')}
							</button>
						{/each}
					</div>
				{/if}
				<button
					type="button"
					class={`semantic-option${newRunSemantic ? ' active' : ''}`}
					aria-pressed={newRunSemantic}
					data-testid="new-run-semantic"
					disabled={creatingLive || !semanticAvailable}
					onclick={() => (newRunSemantic = !newRunSemantic)}
				>
					<b>
						{t('newRunSemantic')} · {t(newRunSemantic ? 'subsystemEnabled' : 'subsystemDisabled')}
					</b>
					<em>{t(semanticAvailable ? 'newRunSemanticHint' : 'newRunSemanticOff')}</em>
				</button>
				{#if newRunError}
					<p class="state-error" role="alert">{newRunError}</p>
				{/if}
				<div class="fork-actions">
					<button class="ghost-btn" type="button" disabled={creatingLive} onclick={closeNewRun}>
						{t('cancel')}
					</button>
					<button
						class="primary-btn"
						type="button"
						disabled={creatingLive}
						onclick={() => void submitNewRun()}
					>
						{creatingLive ? t('creatingRun') : t('createRun')}
					</button>
				</div>
			</div>
		</div>
	{/if}
</div>

<style>
	.lab-root {
		width: 100%;
		height: 100dvh;
		display: grid;
		grid-template-columns: 234px minmax(0, 1fr);
		background: var(--bg);
		color: var(--text);
		font-family: var(--font-ui);
		overflow: hidden;
	}

	.sidebar {
		display: flex;
		flex-direction: column;
		background: var(--side);
		border-right: 1px solid var(--border);
		padding: 20px 16px 18px;
		min-height: 0;
		overflow-y: auto;
	}

	.side-brand {
		display: flex;
		align-items: center;
		gap: 9px;
		height: 36px;
		padding: 0 4px;
		margin-bottom: 20px;
	}

	.brand-name {
		font: 700 18px/1 var(--font-ui);
		letter-spacing: -0.02em;
		color: var(--text);
	}

	.brand-name b {
		font-weight: 500;
		color: var(--muted);
	}

	.lab-badge {
		font: 600 9px/1 var(--font-mono);
		letter-spacing: 0.12em;
		color: var(--accent);
		border: 1px solid var(--border-2);
		padding: 3px 5px;
		border-radius: 4px;
		margin-left: 2px;
	}

	.side-label {
		font: 600 10.5px/1.2 var(--font-mono);
		letter-spacing: 0.11em;
		text-transform: uppercase;
		color: var(--faint);
		margin: 0 4px 9px;
		display: flex;
		justify-content: space-between;
		align-items: center;
	}

	.side-label .count {
		color: var(--muted);
		letter-spacing: 0;
	}

	.fork-open,
	.intervene-open {
		height: 24px;
		padding: 0 7px;
		border: 1px solid color-mix(in srgb, var(--accent) 45%, var(--border));
		border-radius: 6px;
		background: var(--accent-soft);
		color: var(--text);
		font: 600 10.5px/1 var(--font-ui);
		letter-spacing: 0;
		text-transform: none;
	}

	.fork-open:disabled,
	.intervene-open:disabled {
		opacity: 0.45;
		cursor: not-allowed;
	}

	.exp-title {
		font: 600 16px/1.2 var(--font-ui);
		letter-spacing: -0.01em;
		padding: 0 4px;
	}

	.branch-switch {
		display: flex;
		gap: 2px;
		padding: 2px;
		margin: 10px 4px 0;
		border: 1px solid var(--border);
		border-radius: 7px;
		background: var(--panel);
	}

	.branch-btn {
		flex: 1;
		height: 24px;
		border: none;
		border-radius: 5px;
		background: transparent;
		color: var(--muted);
		font: 600 10.5px/1 var(--font-mono);
	}

	.branch-btn.active {
		background: var(--panel-2);
		color: var(--text);
	}

	.branch-btn:disabled {
		opacity: 0.45;
		cursor: not-allowed;
	}

	.exp-meta {
		font: 500 11.5px/1.4 var(--font-ui);
		color: var(--muted);
		padding: 0 4px;
		margin-top: 4px;
	}

	.runs-label {
		margin-top: 20px;
	}

	.runs-list {
		display: flex;
		flex-direction: column;
		gap: 3px;
	}

	.run {
		display: flex;
		align-items: center;
		gap: 9px;
		padding: 8px 9px;
		border-radius: 9px;
		border: 1px solid transparent;
		background: transparent;
		text-align: left;
		min-width: 0;
		width: 100%;
	}

	.run:hover {
		background: var(--panel-2);
	}

	.run.selected {
		background: #151b23;
		border-color: var(--border-2);
		box-shadow: inset 2px 0 0 var(--accent);
	}

	.run-dot {
		width: 8px;
		height: 8px;
		border-radius: 50%;
		flex: none;
	}

	.run-dot.p,
	.dot-p {
		background: var(--py);
	}

	.run-dot.r,
	.dot-r {
		background: var(--rust);
	}

	.dot-p,
	.dot-r {
		width: 8px;
		height: 8px;
		border-radius: 50%;
		display: inline-block;
		flex: none;
	}

	.run-text {
		min-width: 0;
		flex: 1;
	}

	.run-text b {
		display: block;
		font: 600 12.5px/1.2 var(--font-ui);
		letter-spacing: -0.005em;
		color: var(--text);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.run-text em {
		display: block;
		font: 500 10.5px/1.3 var(--font-mono);
		font-style: normal;
		color: var(--muted);
		margin-top: 2px;
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.run-tag {
		font: 500 10px/1 var(--font-mono);
		color: var(--muted);
		border: 1px solid var(--border);
		border-radius: 4px;
		padding: 3px 4px;
		flex: none;
	}

	.env-label {
		margin-top: 20px;
	}

	.kv {
		display: flex;
		justify-content: space-between;
		align-items: baseline;
		padding: 5px 4px;
		font: 500 11.5px/1.2 var(--font-ui);
		color: var(--muted);
		gap: 8px;
	}

	.kv b {
		font: 500 11.5px/1.2 var(--font-mono);
		color: var(--text);
		text-align: right;
	}

	.side-bottom {
		margin-top: auto;
		display: flex;
		flex-direction: column;
		gap: 10px;
		padding-top: 16px;
	}

	.digest-box {
		border: 1px solid var(--border);
		background: #10141a;
		border-radius: 10px;
		padding: 11px 11px 10px;
	}

	.digest-box .side-label {
		margin: 0 0 7px;
	}

	.digest-box code {
		display: block;
		font: 500 11px/1.3 var(--font-mono);
		color: var(--text);
		letter-spacing: -0.01em;
		overflow-wrap: anywhere;
	}

	.digest-status {
		display: flex;
		align-items: center;
		gap: 6px;
		font: 600 11px/1.2 var(--font-ui);
		margin-top: 7px;
	}

	.digest-status i {
		width: 6px;
		height: 6px;
		border-radius: 50%;
		background: currentColor;
		display: block;
	}

	.digest-status.ok {
		color: var(--ok);
	}

	.digest-status.warn {
		color: var(--accent);
	}

	.digest-status.missing {
		color: var(--muted);
	}

	.jump-btn {
		height: 38px;
		border-radius: 9px;
		border: 1px solid var(--border-2);
		background: transparent;
		color: var(--text);
		font: 600 12.5px var(--font-ui);
		display: flex;
		align-items: center;
		justify-content: space-between;
		padding: 0 12px;
	}

	.jump-btn:hover {
		background: var(--panel-2);
	}

	.main-col {
		display: flex;
		flex-direction: column;
		min-width: 0;
		min-height: 0;
		background: var(--bg);
	}

	.topbar {
		height: 60px;
		flex: none;
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 16px;
		padding: 0 28px;
		border-bottom: 1px solid var(--border);
		background: var(--top);
	}

	.crumbs {
		display: flex;
		align-items: center;
		gap: 8px;
		font: 500 12px/1 var(--font-ui);
		color: var(--muted);
		white-space: nowrap;
		overflow: hidden;
	}

	.crumbs b {
		color: var(--text);
		font-weight: 600;
	}

	.crumbs i {
		font-style: normal;
		color: var(--faint);
	}

	.top-actions {
		display: flex;
		align-items: center;
		gap: 8px;
		flex: none;
	}

	.mode-seg {
		display: flex;
		align-items: center;
		gap: 2px;
		padding: 3px;
		border: 1px solid var(--border);
		border-radius: 8px;
		background: var(--panel);
	}

	.mode-seg button {
		height: 26px;
		padding: 0 9px;
		border: none;
		border-radius: 5px;
		background: transparent;
		color: var(--muted);
		font: 600 11px/1 var(--font-ui);
		white-space: nowrap;
	}

	.mode-seg button.active {
		background: var(--panel-2);
		color: var(--text);
	}

	.ws-chip {
		display: inline-flex;
		align-items: center;
		gap: 7px;
		height: 34px;
		padding: 0 11px;
		border: 1px solid var(--border);
		border-radius: 8px;
		font: 500 11.5px/1 var(--font-ui);
		color: var(--muted);
		background: var(--panel);
		white-space: nowrap;
	}

	.ws-chip i {
		width: 7px;
		height: 7px;
		border-radius: 50%;
		display: block;
	}

	.ws-chip.on i {
		background: var(--ok);
		box-shadow: 0 0 0 3px var(--ok-bg);
	}

	.ws-chip.off i {
		background: var(--accent);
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

	.ghost-btn:hover:not(:disabled) {
		background: var(--panel-2);
	}

	.ghost-btn:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}

	.primary-btn {
		height: 34px;
		padding: 0 13px;
		border: none;
		border-radius: 8px;
		background: var(--accent);
		color: var(--accent-ink);
		font: 600 12px var(--font-ui);
		white-space: nowrap;
	}

	.primary-btn:disabled {
		opacity: 0.65;
		cursor: progress;
	}

	main {
		padding: 22px 28px 24px;
		display: flex;
		flex-direction: column;
		gap: 16px;
		flex: 1;
		min-height: 0;
		overflow-y: auto;
	}

	.state-panel {
		width: min(560px, 100%);
		margin: auto;
		padding: 28px 26px;
		border-radius: var(--radius-panel);
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 12px;
	}

	.state-panel h1 {
		font: 600 26px/1.15 var(--font-ui);
		letter-spacing: -0.02em;
		margin: 0;
	}

	.state-panel p {
		font: 500 13.5px/1.5 var(--font-ui);
		color: var(--muted);
		margin: 0;
	}

	.state-panel .state-error {
		font-family: var(--font-mono);
		font-size: 11.5px;
		color: var(--accent);
		overflow-wrap: anywhere;
	}

	.spinner {
		width: 22px;
		height: 22px;
		border-radius: 50%;
		border: 2px solid var(--border-2);
		border-top-color: var(--accent);
		animation: spin 0.8s linear infinite;
	}

	@keyframes spin {
		to {
			transform: rotate(360deg);
		}
	}

	.eyebrow {
		font: 600 11px/1.2 var(--font-mono);
		letter-spacing: 0.11em;
		text-transform: uppercase;
		color: var(--accent);
	}

	.alert {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 12px;
		border: 1px solid color-mix(in srgb, var(--accent) 40%, var(--border));
		background: var(--accent-soft);
		border-radius: 10px;
		padding: 10px 14px;
		font: 600 12.5px/1.3 var(--font-ui);
		color: var(--text);
	}

	.alert-btn {
		height: 30px;
		padding: 0 10px;
		border-radius: 7px;
		border: 1px solid var(--border-2);
		background: var(--panel);
		color: var(--text);
		font: 600 11.5px var(--font-ui);
		flex: none;
	}

	.main-head {
		display: flex;
		align-items: flex-end;
		justify-content: space-between;
		gap: 20px;
		flex: none;
	}

	.main-head .eyebrow {
		margin-bottom: 6px;
	}

	.main-head h1 {
		font: 600 31px/1.05 var(--font-ui);
		letter-spacing: -0.025em;
		margin: 0;
	}

	.main-head h1 span {
		font-weight: 400;
		color: var(--faint);
		padding: 0 3px;
	}

	.sub {
		font: 500 13px/1.4 var(--font-ui);
		color: var(--muted);
		margin-top: 6px;
	}

	.lineage-chip {
		display: inline-block;
		margin-top: 7px;
		padding: 4px 7px;
		border: 1px solid var(--border);
		border-radius: 5px;
		background: var(--panel);
		font: 500 10.5px/1.2 var(--font-mono);
		color: var(--muted);
	}

	.lineage-chip.non-spatial {
		margin-left: 6px;
		border-color: color-mix(in srgb, var(--accent) 50%, var(--border));
		background: var(--accent-soft);
		color: var(--text);
	}

	.non-spatial-note {
		margin-top: 8px;
		padding: 8px 10px;
		border: 1px dashed var(--border-2);
		border-radius: 8px;
		color: var(--muted);
		font: 500 11px/1.35 var(--font-ui);
		text-align: center;
	}

	.head-side {
		display: flex;
		align-items: center;
		gap: 8px;
		padding-bottom: 2px;
		flex-wrap: wrap;
		justify-content: flex-end;
	}

	.advance-group {
		display: flex;
		align-items: center;
		gap: 6px;
	}

	.advance-btn {
		height: 32px;
		padding: 0 11px;
		border-radius: 8px;
		border: 1px solid color-mix(in srgb, var(--accent) 45%, var(--border));
		background: var(--accent-soft);
		color: var(--text);
		font: 600 11.5px var(--font-ui);
		white-space: nowrap;
	}

	.advance-btn:hover:not(:disabled) {
		background: color-mix(in srgb, var(--accent) 20%, var(--panel));
	}

	.advance-btn:disabled {
		opacity: 0.45;
		cursor: not-allowed;
	}

	.advance-btn.play-toggle {
		width: 32px;
		padding: 0;
		display: inline-flex;
		align-items: center;
		justify-content: center;
	}

	.advance-btn.play-toggle.active {
		background: var(--accent);
		border-color: var(--accent);
		color: var(--accent-ink);
	}

	.advance-btn.event-toggle.active {
		background: var(--accent-soft);
		border-color: var(--accent);
		color: var(--text);
	}

	.speed-group {
		display: flex;
		align-items: center;
		gap: 2px;
		padding: 2px;
		border: 1px solid var(--border);
		border-radius: 8px;
		background: var(--panel);
	}

	.speed-btn {
		height: 26px;
		padding: 0 7px;
		border: none;
		border-radius: 5px;
		background: transparent;
		color: var(--muted);
		font: 600 10.5px/1 var(--font-mono);
	}

	.speed-btn.active {
		background: var(--accent-soft);
		color: var(--text);
	}

	.speed-btn:disabled {
		opacity: 0.45;
		cursor: not-allowed;
	}

	.ok-chip {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		height: 32px;
		padding: 0 11px;
		border-radius: var(--radius-pill);
		border: 1px solid var(--ok-border);
		background: var(--ok-bg);
		color: var(--ok);
		font: 600 12px/1 var(--font-ui);
		white-space: nowrap;
	}

	.ok-chip.warn {
		background: var(--accent-soft);
		border-color: color-mix(in srgb, var(--accent) 40%, transparent);
		color: var(--accent);
	}

	.meta-chip {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		height: 32px;
		padding: 0 11px;
		border-radius: var(--radius-pill);
		border: 1px solid var(--border);
		background: var(--panel);
		font: 600 11.5px/1 var(--font-ui);
		color: var(--muted);
		white-space: nowrap;
	}

	.meta-chip .dot-r {
		margin-left: 4px;
	}

	.panel {
		background: var(--panel);
		border: 1px solid var(--border);
		border-radius: var(--radius-panel);
	}

	.timeline-panel {
		flex: none;
		padding: 14px 18px 11px;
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

	.panel-legend {
		display: flex;
		align-items: center;
		gap: 15px;
		font: 500 11.5px/1 var(--font-ui);
		color: var(--muted);
	}

	.panel-legend span {
		display: flex;
		align-items: center;
		gap: 6px;
	}

	.panel-legend .muted {
		color: var(--faint);
		font-family: var(--font-mono);
		font-size: 10.5px;
	}

	.tl-scroll {
		overflow-x: auto;
	}

	.tl-inner {
		min-width: 520px;
	}

	/* Long scenarios: fixed-width ticks, with each label on its own line. */
	.tl-scroll.long {
		overflow-x: auto;
		scroll-snap-type: x mandatory;
	}

	.long .tick-num {
		scroll-snap-align: start;
	}

	.long .tl-inner {
		width: calc(100% * var(--ticks) / var(--visible-ticks));
		min-width: 0;
	}

	.long .axis,
	.long .lane,
	.long .events-grid {
		grid-template-columns: repeat(var(--ticks), minmax(0, 1fr));
	}

	.long .tl-row,
	.long .events-row {
		grid-template-columns: minmax(0, 1fr);
		height: auto;
	}

	.long .tl-axis-label {
		display: none;
	}

	.long .engine-cell,
	.long .events-label {
		position: sticky;
		left: 0;
		justify-self: start;
		padding: 6px 2px 2px;
	}

	.long .evlabel {
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.tl-row {
		display: grid;
		grid-template-columns: 162px minmax(0, 1fr);
		align-items: center;
	}

	.tl-axis-label {
		height: 22px;
	}

	.axis {
		display: grid;
		grid-template-columns: repeat(var(--ticks, 11), minmax(0, 1fr));
		height: 22px;
		align-items: center;
	}

	.tick-num {
		font: 500 11.5px/1 var(--font-mono);
		color: var(--muted);
		text-align: center;
	}

	.tick-num.sel {
		color: var(--accent);
		font-weight: 600;
	}

	.engine-cell {
		display: flex;
		align-items: center;
		gap: 6px;
		font: 600 13px/1 var(--font-ui);
		color: var(--text);
		padding-left: 2px;
	}

	.engine-cell em {
		font: 500 10.5px/1 var(--font-mono);
		font-style: normal;
		color: var(--muted);
		margin-left: 1px;
	}

	.engine-tick {
		margin-left: 2px;
		padding: 2px 4px;
		border: 1px solid var(--border);
		border-radius: 4px;
		font: 500 10px/1 var(--font-mono);
		color: var(--muted);
	}

	.lane {
		display: grid;
		grid-template-columns: repeat(var(--ticks, 11), minmax(0, 1fr));
		height: 44px;
		position: relative;
	}

	.lane::before {
		content: '';
		position: absolute;
		left: 0;
		right: 0;
		top: 50%;
		height: 1.5px;
		background: var(--lane-line);
		z-index: 0;
	}

	.cell {
		position: relative;
		display: flex;
		align-items: center;
		justify-content: center;
		height: 44px;
		border: none;
		background: transparent;
		padding: 0;
		border-radius: 0;
	}

	.cell:disabled {
		cursor: default;
	}

	.cell.sel {
		background: var(--sel);
		box-shadow:
			inset 1px 0 0 color-mix(in srgb, var(--accent) 35%, transparent),
			inset -1px 0 0 color-mix(in srgb, var(--accent) 35%, transparent);
	}

	.cell:not(:disabled):hover {
		background: var(--panel-2);
	}

	.cell.sel:not(:disabled):hover {
		background: var(--sel);
	}

	.chk {
		width: 5px;
		height: 5px;
		border-radius: 50%;
		background: var(--chk);
		position: relative;
		z-index: 1;
		display: block;
	}

	.ev {
		position: absolute;
		width: 12px;
		height: 12px;
		border-radius: 50%;
		z-index: 2;
		display: block;
	}

	.ev.p {
		background: var(--py);
		box-shadow:
			0 0 0 4px var(--py-soft),
			0 0 12px rgba(244, 91, 203, 0.45);
	}

	.ev.r {
		background: var(--rust);
		box-shadow:
			0 0 0 4px var(--rust-soft),
			0 0 12px rgba(189, 238, 75, 0.35);
	}

	.ev.last {
		width: 14px;
		height: 14px;
	}

	.events-row {
		display: grid;
		grid-template-columns: 162px minmax(0, 1fr);
		align-items: center;
		height: 26px;
		margin-top: 1px;
	}

	.events-label {
		font: 600 10.5px/1 var(--font-mono);
		letter-spacing: 0.11em;
		text-transform: uppercase;
		color: var(--faint);
		padding-left: 2px;
	}

	.events-grid {
		display: grid;
		grid-template-columns: repeat(var(--ticks, 11), minmax(0, 1fr));
		height: 26px;
		align-items: center;
	}

	.evlabel {
		font: 500 11.5px/1 var(--font-mono);
		color: var(--muted);
		text-align: center;
		white-space: nowrap;
	}

	.evlabel.sel {
		color: var(--accent);
		font-weight: 600;
	}

	.detail-grid {
		display: grid;
		grid-template-columns: 1.05fr 0.95fr;
		gap: 16px;
		flex: none;
		min-height: 0;
	}

	.detail-card {
		padding: 16px 20px 17px;
		display: flex;
		flex-direction: column;
		min-width: 0;
		min-height: 0;
	}

	.dialogue-card {
		background: linear-gradient(180deg, #12171e, #10141a);
	}

	.dialogue-card .panel-head {
		margin-bottom: 6px;
	}

	.mini-chip {
		display: inline-flex;
		align-items: center;
		gap: 5px;
		height: 24px;
		padding: 0 8px;
		border-radius: 6px;
		border: 1px solid var(--border);
		font: 600 11px/1 var(--font-mono);
		color: var(--muted);
		white-space: nowrap;
	}

	.mini-chip.ok {
		background: var(--ok-bg);
		border-color: var(--ok-border);
		color: var(--ok);
	}

	.resident-tabs {
		display: flex;
		gap: 6px;
		margin-bottom: 10px;
		flex-wrap: wrap;
	}

	.resident-tab {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		height: 30px;
		padding: 0 9px 0 5px;
		border-radius: 8px;
		border: 1px solid var(--border);
		background: var(--panel-2);
		color: var(--muted);
		font: 600 11.5px/1 var(--font-ui);
	}

	.resident-tab img {
		width: 20px;
		height: 20px;
		border-radius: 5px;
		image-rendering: pixelated;
		object-fit: cover;
	}

	.resident-tab.active {
		background: var(--accent-soft);
		border-color: color-mix(in srgb, var(--accent) 55%, transparent);
		color: var(--text);
	}

	.quote-block {
		min-width: 0;
	}

	.quote-eyebrow {
		color: var(--accent);
	}

	blockquote {
		font: 500 22px/1.35 var(--font-ui);
		letter-spacing: -0.018em;
		color: var(--text);
		max-width: 440px;
		margin: 8px 0 6px;
	}

	blockquote.empty-copy {
		color: var(--muted);
		font-weight: 400;
	}

	.quote-attr {
		display: flex;
		align-items: center;
		gap: 7px;
		flex-wrap: wrap;
		font: 500 12px/1.4 var(--font-ui);
		color: var(--muted);
	}

	.quote-chips {
		display: flex;
		align-items: center;
		gap: 7px;
		flex-wrap: wrap;
		margin-top: 9px;
	}

	.chip-label {
		font: 500 11.5px/1 var(--font-ui);
		color: var(--muted);
	}

	.quote-chips code {
		font: 500 12px/1 var(--font-mono);
		color: var(--text);
		background: var(--panel-2);
		border: 1px solid var(--border);
		border-radius: 5px;
		padding: 4px 6px;
	}

	.rule {
		height: 1px;
		background: var(--border);
		margin: 14px 0 13px;
	}

	.split {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 24px;
	}

	.sub-col {
		min-width: 0;
	}

	.mini-label {
		font: 600 10.5px/1.2 var(--font-mono);
		letter-spacing: 0.11em;
		text-transform: uppercase;
		color: var(--faint);
		margin-bottom: 8px;
	}

	.belief-line {
		display: flex;
		align-items: center;
		gap: 8px;
		flex-wrap: wrap;
	}

	.belief-chip {
		display: inline-flex;
		align-items: center;
		gap: 5px;
		height: 26px;
		padding: 0 9px;
		border-radius: 6px;
		border: 1px solid var(--border);
		font: 600 11.5px/1 var(--font-mono);
		white-space: nowrap;
	}

	.belief-chip.ok {
		background: var(--ok-bg);
		border-color: var(--ok-border);
		color: var(--ok);
	}

	.belief-chip.info {
		background: color-mix(in srgb, var(--cyan) 14%, transparent);
		border-color: color-mix(in srgb, var(--cyan) 40%, transparent);
		color: var(--cyan);
	}

	.belief-chip.warn {
		background: var(--accent-soft);
		border-color: color-mix(in srgb, var(--accent) 40%, transparent);
		color: var(--accent);
	}

	.belief-chip.none {
		background: var(--panel-2);
		color: var(--muted);
	}

	.conf {
		font: 500 11.5px/1 var(--font-mono);
		color: var(--muted);
	}

	.source-line {
		font: 500 11.5px/1.3 var(--font-ui);
		color: var(--muted);
		margin-top: 7px;
	}

	.source-line b {
		font-family: var(--font-mono);
		font-weight: 500;
		color: var(--text);
	}

	.mem-title {
		margin-top: 15px;
	}

	.mem-line {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 8px;
		height: 29px;
		border-bottom: 1px solid var(--border);
		font: 500 12px/1 var(--font-mono);
	}

	.mem-line:first-of-type {
		border-top: 1px solid var(--border);
	}

	.mem-line code {
		color: var(--text);
		font-family: inherit;
		overflow-wrap: anywhere;
	}

	.mem-line span {
		font-size: 10.5px;
		text-transform: uppercase;
		letter-spacing: 0.07em;
		color: var(--faint);
		flex: none;
	}

	.metrics {
		display: flex;
		flex-direction: column;
		gap: 10px;
		margin-top: 1px;
	}

	.metric {
		display: flex;
		flex-direction: column;
		gap: 5px;
	}

	.mlabel {
		display: flex;
		align-items: baseline;
		justify-content: space-between;
		font: 500 12px/1 var(--font-ui);
		color: var(--muted);
	}

	.mlabel b {
		font: 500 11.5px/1 var(--font-mono);
		color: var(--text);
	}

	.track {
		height: 6px;
		border-radius: 99px;
		background: var(--panel-2);
		border: 1px solid var(--border);
		overflow: hidden;
	}

	.track i {
		display: block;
		height: 100%;
		border-radius: 99px;
	}

	.track i.negative {
		margin-left: auto;
		opacity: 0.85;
	}

	.metric:nth-child(1) .track i {
		background: var(--cyan);
	}

	.metric:nth-child(2) .track i {
		background: var(--accent);
	}

	.metric:nth-child(3) .track i {
		background: var(--rust);
	}

	.empty-inline {
		font: 500 12px/1.4 var(--font-ui);
		color: var(--muted);
		margin: 0;
	}

	.chain {
		display: flex;
		align-items: center;
		gap: 9px;
		margin-top: 12px;
		padding: 9px 11px;
		border: 1px solid var(--border);
		border-radius: 9px;
		background: var(--panel-2);
		white-space: nowrap;
		overflow-x: auto;
	}

	.chain-item {
		display: flex;
		flex-direction: column;
		gap: 3px;
		min-width: 0;
	}

	.chain-item .mini-label {
		margin: 0;
		font-size: 9.5px;
		letter-spacing: 0.1em;
	}

	.chain-item code {
		font: 500 11.5px/1.1 var(--font-mono);
		color: var(--text);
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.chain-arrow {
		font: 500 12px/1 var(--font-mono);
		color: var(--faint);
		flex: none;
		font-style: normal;
	}

	.card-foot {
		display: flex;
		align-items: center;
		gap: 16px;
		border-top: 1px solid var(--border);
		padding-top: 10px;
		margin-top: auto;
		font: 500 11px/1.2 var(--font-mono);
		color: var(--text);
		white-space: nowrap;
		flex-wrap: wrap;
	}

	.chain + .card-foot {
		margin-top: auto;
		margin-top: 12px;
	}

	.card-foot span {
		display: flex;
		align-items: center;
		gap: 6px;
	}

	.card-foot em {
		font-style: normal;
		font-weight: 600;
		font-size: 10px;
		letter-spacing: 0.1em;
		text-transform: uppercase;
		color: var(--faint);
	}

	.card-foot span:last-child {
		margin-left: auto;
	}

	.runs-card .panel-head {
		margin-bottom: 4px;
	}

	.panel-meta {
		font: 500 11px/1 var(--font-mono);
		color: var(--faint);
	}

	.table-wrap {
		overflow-x: auto;
	}

	.table {
		min-width: 430px;
	}

	.thead,
	.trow {
		display: grid;
		grid-template-columns: 1.5fr 0.85fr 0.7fr 0.5fr 0.85fr;
		align-items: center;
		gap: 4px;
	}

	.thead {
		padding: 7px 6px 7px 0;
		border-bottom: 1px solid var(--border);
		font: 600 10px/1 var(--font-mono);
		letter-spacing: 0.09em;
		text-transform: uppercase;
		color: var(--faint);
	}

	.thead span:last-child {
		text-align: right;
	}

	.trow {
		width: 100%;
		border: none;
		background: transparent;
		border-bottom: 1px solid var(--border);
		padding: 0 6px 0 0;
		height: 37px;
		text-align: left;
		font: 500 12px/1 var(--font-mono);
		color: var(--muted);
		white-space: nowrap;
	}

	.trow:hover {
		background: var(--panel-2);
	}

	.trow.sel {
		background: var(--row-sel);
		box-shadow: inset 2px 0 0 var(--accent);
	}

	.trow.sel .run-id {
		color: var(--text);
	}

	.trow > span:last-child {
		text-align: right;
	}

	.run-id {
		min-width: 0;
		white-space: nowrap;
		color: var(--text);
		font-weight: 500;
		overflow: hidden;
		text-overflow: ellipsis;
		padding-left: 6px;
	}

	.eng {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		font-family: var(--font-ui);
		font-weight: 600;
		font-size: 12px;
		color: var(--text);
	}

	.eng .dot-p,
	.eng .dot-r {
		width: 6px;
		height: 6px;
	}

	.st {
		display: inline-flex;
		align-items: center;
		height: 22px;
		padding: 0 7px;
		border-radius: 5px;
		border: 1px solid var(--border);
		font: 600 10px/1 var(--font-ui);
		color: var(--muted);
	}

	.st.ok {
		background: var(--ok-bg);
		border-color: var(--ok-border);
		color: var(--ok);
	}

	.st.warn {
		background: var(--accent-soft);
		border-color: color-mix(in srgb, var(--accent) 40%, transparent);
		color: var(--accent);
	}

	.feed-label {
		display: flex;
		align-items: center;
		justify-content: space-between;
		margin: 13px 0 5px;
	}

	.feed-label .mini-label {
		margin-bottom: 0;
	}

	.feed-label em {
		font: 500 10px/1 var(--font-mono);
		font-style: normal;
		color: var(--faint);
	}

	.feed-label em.feed-on::before,
	.feed-label em.feed-off::before {
		content: '';
		display: inline-block;
		width: 6px;
		height: 6px;
		border-radius: 50%;
		margin-right: 5px;
	}

	.feed-label em.feed-on::before {
		background: var(--ok);
	}

	.feed-label em.feed-off::before {
		background: var(--accent);
	}

	.feed-row {
		display: flex;
		align-items: center;
		gap: 8px;
		height: 25px;
		font: 500 11px/1 var(--font-mono);
		color: var(--muted);
		white-space: nowrap;
		overflow: hidden;
	}

	.feed-row .seq {
		color: var(--faint);
		width: 26px;
		flex: none;
	}

	.feed-row .tk {
		color: var(--faint);
		width: 24px;
		flex: none;
	}

	.feed-row .kind {
		width: 78px;
		flex: none;
		color: var(--accent);
		font-weight: 600;
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.feed-row .detail {
		color: var(--text);
		overflow: hidden;
		text-overflow: ellipsis;
		min-width: 0;
	}

	@media (max-width: 1180px) and (min-width: 921px) {
		.lab-root {
			grid-template-columns: 210px minmax(0, 1fr);
		}

		.sidebar {
			padding: 18px 12px 14px;
		}

		main {
			padding: 18px 18px 20px;
		}

		.topbar {
			padding: 0 18px;
		}

		.ws-text {
			display: none;
		}

		.tl-row {
			grid-template-columns: 138px minmax(0, 1fr);
		}

		.events-row {
			grid-template-columns: 138px minmax(0, 1fr);
		}
	}

	.modal-backdrop {
		position: fixed;
		inset: 0;
		z-index: 100;
		display: flex;
		align-items: center;
		justify-content: center;
		padding: 20px;
		background: rgba(3, 6, 12, 0.72);
		-webkit-backdrop-filter: blur(4px);
		backdrop-filter: blur(4px);
	}

	.run-actions {
		display: flex;
		gap: 6px;
	}

	.intervention-modal {
		max-height: min(88vh, 720px);
		overflow-y: auto;
		width: min(560px, calc(100vw - 32px));
	}

	.intervention-modal .fork-input {
		width: 100%;
	}

	.intervention-modal .fork-input-row {
		align-items: flex-start;
	}

	.intervention-modal .fork-input-row > div {
		flex: 1;
		min-width: 0;
	}

	.intervention-modal textarea.fork-input {
		height: auto;
		min-height: 64px;
		padding: 8px 10px;
		resize: vertical;
	}

	.society-card {
		flex: none;
	}

	.society-grid {
		display: grid;
		grid-template-columns: repeat(4, minmax(0, 1fr));
		gap: 16px;
		margin-top: 10px;
	}

	.pending-events {
		display: flex;
		flex-direction: column;
		gap: 6px;
		padding: 8px 10px;
		border: 1px solid var(--border);
		border-radius: 8px;
		background: var(--panel-2);
	}

	.pending-row {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 8px;
		font: 500 11.5px/1.3 var(--font-ui);
		color: var(--muted);
	}

	.pending-row code {
		color: var(--text);
		font: 600 11px/1.2 var(--font-mono);
	}

	.pending-row em {
		font-style: normal;
		font-family: var(--font-mono);
		color: var(--faint);
	}

	.pending-row button {
		margin-left: auto;
	}

	.society-row {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
		align-items: baseline;
		margin-top: 6px;
		font: 500 12px/1.35 var(--font-ui);
		color: var(--muted);
	}

	.society-row code {
		font: 600 11px/1.2 var(--font-mono);
		color: var(--text);
	}

	.society-row em,
	.society-intervention {
		font: 500 11px/1.4 var(--font-mono);
		font-style: normal;
		color: var(--faint);
	}

	.society-intervention {
		margin: 8px 0 0;
		color: var(--text);
	}

	@media (max-width: 1180px) and (min-width: 921px) {
		.society-grid {
			grid-template-columns: repeat(2, minmax(0, 1fr));
		}
	}

	@media (max-width: 920px) {
		.society-grid {
			grid-template-columns: 1fr;
		}
	}

	.fork-modal {
		width: min(440px, 100%);
		/* The scenario catalog can outgrow short viewports: scroll, never clip. */
		max-height: 100%;
		overflow-y: auto;
		padding: 20px;
		display: flex;
		flex-direction: column;
		gap: 10px;
		border-radius: var(--radius-panel);
		background: var(--panel);
		box-shadow: 0 24px 60px rgba(0, 0, 0, 0.5);
	}

	.fork-head {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: 12px;
	}

	.fork-head h2 {
		margin: 4px 0 0;
		font: 600 22px/1.1 var(--font-ui);
		letter-spacing: -0.015em;
	}

	.modal-close {
		width: 32px;
		height: 32px;
		border: 1px solid var(--border);
		border-radius: 8px;
		background: var(--panel-2);
		color: var(--text);
		font: 500 18px/1 var(--font-mono);
		flex: none;
	}

	.fork-copy {
		margin: 2px 0 4px;
		font: 500 13px/1.45 var(--font-ui);
		color: var(--muted);
	}

	.subsystem-hint {
		font-size: 12px;
	}

	.fork-field {
		font: 600 10.5px/1.2 var(--font-mono);
		letter-spacing: 0.11em;
		text-transform: uppercase;
		color: var(--faint);
	}

	.fork-input-row {
		display: flex;
		align-items: center;
		gap: 10px;
	}

	.fork-input {
		width: 110px;
		height: 38px;
		padding: 0 10px;
		border: 1px solid var(--border-2);
		border-radius: 8px;
		background: var(--panel-2);
		color: var(--text);
		font: 500 14px/1 var(--font-mono);
	}

	.fork-range {
		font: 500 11px/1 var(--font-mono);
		color: var(--muted);
	}

	.fork-hint,
	.fork-branch-hint {
		margin: 0;
		font: 500 12px/1.4 var(--font-ui);
		color: var(--muted);
	}

	.fork-modal .state-error {
		margin: 0;
		font: 500 11.5px/1.4 var(--font-mono);
		color: var(--accent);
		overflow-wrap: anywhere;
	}

	.scenario-options {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		gap: 8px;
	}

	.scenario-option {
		min-height: 52px;
		padding: 9px 11px;
		border: 1px solid var(--border);
		border-radius: 10px;
		background: var(--panel-2);
		color: var(--text);
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		justify-content: center;
		gap: 3px;
		text-align: left;
	}

	.scenario-option b {
		font: 600 13px/1.1 var(--font-ui);
	}

	.scenario-option em {
		font: 500 10px/1.2 var(--font-mono);
		font-style: normal;
		color: var(--muted);
	}

	.scenario-option.active {
		border-color: var(--accent);
		background: var(--accent-soft);
	}

	.branch-options {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
	}

	.branch-option {
		flex: 1;
		min-width: 92px;
		justify-content: center;
	}

	.semantic-option {
		width: 100%;
		min-height: 44px;
		margin-top: 12px;
		padding: 10px 12px;
		border: 1px solid var(--border-2);
		border-radius: 8px;
		background: transparent;
		color: var(--text);
		text-align: left;
	}

	.semantic-option.active {
		border-color: var(--accent);
		background: var(--accent-soft);
	}

	.semantic-option b,
	.semantic-option em {
		display: block;
		font: 600 13px/1.4 var(--font-ui);
	}

	.semantic-option em {
		font-weight: 500;
		font-size: 12px;
		color: var(--muted);
	}

	.branch-option.active {
		border-color: var(--accent);
		background: var(--accent-soft);
	}

	.fork-actions {
		display: flex;
		justify-content: flex-end;
		gap: 8px;
		margin-top: 8px;
	}

	@media (max-width: 920px) {
		.lab-root {
			display: flex;
			flex-direction: column;
			height: auto;
			min-height: 100dvh;
			overflow: visible;
		}

		.sidebar {
			border-right: none;
			border-bottom: 1px solid var(--border);
			padding: 12px 12px 12px;
			overflow: visible;
		}

		.side-brand {
			margin-bottom: 10px;
			padding: 0;
		}

		.exp-meta {
			padding: 0;
		}

		.exp-title {
			padding: 0;
		}

		.runs-label {
			margin-top: 12px;
		}

		.runs-list {
			flex-direction: row;
			overflow-x: auto;
			gap: 6px;
			padding-bottom: 3px;
		}

		.run {
			width: auto;
			flex: 0 0 auto;
			margin: 0;
			border-color: var(--border);
			background: var(--panel);
			padding: 7px 9px;
		}

		.run.selected {
			background: #151b23;
		}

		.run-tag {
			display: none;
		}

		.env-label,
		.kv {
			display: none;
		}

		.side-bottom {
			flex-direction: row;
			align-items: center;
			padding-top: 10px;
		}

		.digest-box {
			display: none;
		}

		.jump-btn {
			width: auto;
			flex: 1;
			padding: 0 12px;
		}

		.topbar {
			height: auto;
			padding: 10px 12px;
			flex-wrap: wrap;
			gap: 8px;
			position: sticky;
			top: 0;
			z-index: 30;
		}

		.crumbs {
			font-size: 11px;
			flex: 1 1 100%;
		}

		.top-actions {
			width: 100%;
			flex-wrap: wrap;
		}

		.ws-chip {
			flex: 1;
			min-width: 0;
			overflow: hidden;
			text-overflow: ellipsis;
		}

		.ws-text {
			overflow: hidden;
			text-overflow: ellipsis;
			white-space: nowrap;
		}

		main {
			overflow: visible;
			padding: 14px 12px 24px;
			gap: 12px;
		}

		.main-head {
			flex-direction: column;
			align-items: flex-start;
			gap: 10px;
		}

		.main-head h1 {
			font-size: 27px;
		}

		.head-side {
			justify-content: flex-start;
			padding-bottom: 0;
		}

		.advance-group {
			flex-wrap: wrap;
			gap: 5px;
		}

		.timeline-panel {
			padding: 12px 12px 9px;
		}

		.panel-head {
			flex-wrap: wrap;
			gap: 6px;
		}

		.panel-legend {
			flex-wrap: wrap;
			gap: 8px 12px;
		}

		.tl-inner {
			min-width: 500px;
		}

		.detail-grid {
			grid-template-columns: 1fr;
			flex: none;
		}

		.detail-card {
			padding: 14px;
		}

		blockquote {
			font-size: 20px;
		}

		.split {
			grid-template-columns: 1fr;
			gap: 16px;
		}

		.chain {
			flex-wrap: wrap;
			white-space: normal;
		}

		.card-foot {
			gap: 10px 14px;
			white-space: normal;
		}

		.card-foot span:last-child {
			margin-left: 0;
		}

		.table {
			min-width: 430px;
		}
		.mode-seg {
			flex: none;
		}

		.runs-list {
			display: grid;
			grid-template-columns: 1fr 1fr;
			gap: 6px;
			overflow: visible;
		}

		.run {
			width: 100%;
			min-width: 0;
		}

		.tl-scroll {
			overflow-x: visible;
		}

		.tl-inner {
			min-width: 0;
		}

		.axis,
		.lane,
		.events-grid {
			grid-template-columns: repeat(6, minmax(44px, 1fr));
		}

		.axis {
			height: auto;
		}

		.events-grid {
			height: auto;
		}

		.lane::before {
			display: none;
		}

		.tl-row {
			grid-template-columns: 1fr;
		}

		.tl-axis-label {
			display: none;
		}

		.engine-cell {
			padding: 6px 2px 1px;
			font-size: 12.5px;
		}

		.lane {
			height: auto;
		}

		.cell {
			height: 44px;
		}

		.tick-num {
			font-size: 10px;
		}

		.events-row {
			grid-template-columns: 1fr;
			height: auto;
			margin-top: 2px;
		}

		.events-label {
			padding: 3px 2px 1px;
			font-size: 9.5px;
		}

		.events-grid {
			height: 22px;
		}

		.evlabel {
			font-size: 9.5px;
		}

		.table-wrap {
			overflow-x: visible;
		}

		.table {
			min-width: 0;
		}

		.thead,
		.trow {
			grid-template-columns: 1.45fr 0.74fr 0.68fr 0.43fr 0.86fr;
			gap: 2px;
		}

		.thead {
			font-size: 8.5px;
			letter-spacing: 0.04em;
			padding: 6px 4px 6px 0;
		}

		.trow {
			font-size: 10px;
			height: 36px;
			padding-right: 4px;
		}

		.run-id {
			padding-left: 5px;
		}

		.eng {
			font-size: 10.5px;
			gap: 4px;
		}

		.eng .dot-p,
		.eng .dot-r {
			width: 5px;
			height: 5px;
		}

		.st {
			font-size: 9px;
			height: 20px;
			padding: 0 5px;
		}

		.feed-row {
			display: grid;
			grid-template-columns: 24px 22px 66px minmax(0, 1fr);
			gap: 6px;
			height: auto;
			min-height: 24px;
			padding: 3px 0;
			align-items: start;
			white-space: normal;
			overflow: visible;
			font-size: 10.5px;
			line-height: 1.25;
		}

		.feed-row .seq,
		.feed-row .tk {
			width: auto;
		}

		.feed-row .kind {
			width: auto;
			font-size: 10px;
		}

		.feed-row .detail {
			white-space: normal;
			overflow: visible;
			text-overflow: clip;
			overflow-wrap: anywhere;
		}

		.chain-item code {
			overflow: visible;
			text-overflow: clip;
			white-space: normal;
			overflow-wrap: anywhere;
		}

		.chain-arrow {
			display: none;
		}
		.top-actions {
			gap: 6px;
		}

		.top-actions .ghost-btn {
			padding: 0 9px;
		}

		.mode-seg button {
			padding: 0 8px;
		}

		.ws-chip {
			flex: none;
			width: 38px;
			padding: 0;
			justify-content: center;
		}

		.ws-chip .ws-text {
			display: none;
		}

		.top-actions .primary-btn {
			flex: 1 1 100%;
		}
	}
</style>
