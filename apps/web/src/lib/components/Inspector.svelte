<script lang="ts">
	import { resolve } from '$app/paths';
	import { translate, type Locale } from '#lib/i18n';
	import {
		beliefKey,
		kindKey,
		provenanceKey,
		residentName,
		type Resident
	} from '#lib/data/jandaia';
	import type { Snippet } from 'svelte';
	import type { EngineId } from '#lib/engine/types';
	import type { ResidentView } from '#lib/engine/view';

	interface Props {
		locale: Locale;
		tick: number;
		resident: Resident;
		view: ResidentView;
		engine: EngineId;
		runId: string;
		mode: 'replay' | 'live';
		showLabLink?: boolean;
		children?: Snippet;
	}

	let {
		locale,
		tick,
		resident,
		view,
		engine,
		runId,
		mode,
		showLabLink = true,
		children
	}: Props = $props();

	const t = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
		translate(locale, key, vars);

	const headlineText = $derived(
		view.headline.kind === 'empty'
			? t('noRecords')
			: view.headline.kind === 'dialogue'
				? `“${view.headline.text}”`
				: view.headline.text
	);

	const headlineEyebrow = $derived(
		view.headline.kind === 'empty'
			? t('emptyEyebrow', { tick })
			: view.headline.kind === 'dialogue'
				? t('dialogueEyebrow', { tick })
				: t('memoryEyebrow', { tick })
	);

	const attribution = $derived.by(() => {
		const headline = view.headline;
		if (headline.kind === 'empty') return null;
		if (headline.kind === 'memory') {
			return `${resident.name} · ${t(kindKey(headline.memoryKind))}`;
		}
		if (headline.isSpeaker) {
			if (!headline.subjectId) {
				return t('dialogueReported', {
					from: residentName(headline.speakerId),
					to: residentName(headline.toId)
				});
			}
			return t('dialogueAbout', {
				from: residentName(headline.speakerId),
				to: residentName(headline.toId),
				subject: residentName(headline.subjectId)
			});
		}
		return t('dialogueReported', {
			from: residentName(headline.speakerId),
			to: residentName(headline.toId)
		});
	});

	const beliefTone = $derived(
		view.belief.value === 'paid'
			? 'ok'
			: view.belief.value === 'open'
				? 'info'
				: view.belief.value === 'overdue'
					? 'warn'
					: 'none'
	);

	const metrics = $derived(
		[
			{ label: t('trust'), value: view.relationship.trust },
			{ label: t('affection'), value: view.relationship.affection },
			{ label: t('attraction'), value: view.relationship.attraction }
		].filter((metric): metric is { label: string; value: number } => metric.value !== null)
	);

	function widthFor(value: number): string {
		return `${Math.min(100, Math.abs(value) * 100)}%`;
	}

	function formatValue(value: number): string {
		const fixed = value.toFixed(2);
		return fixed === '-0.00' ? '0.00' : fixed;
	}
</script>

<aside class="inspector glass" aria-label={t('selectedResident')}>
	<div class="insp-top">
		<span class="eyebrow">{t('selectedResident')}</span>
		<span class="mini-chip">{t('tickChip', { tick })}</span>
	</div>

	<div class="identity">
		<img class="avatar" src={resident.avatar} alt="" width="56" height="56" />
		<div>
			<div class="name">{resident.name}</div>
			<div class="role">{t(resident.roleKey)}</div>
		</div>
	</div>

	<div class="quote">
		<div class="eyebrow quote-eyebrow">{headlineEyebrow}</div>
		<p class={view.headline.kind === 'empty' ? 'empty-copy' : undefined}>{headlineText}</p>
		{#if attribution}
			<div class="attr">{attribution}</div>
		{/if}
	</div>

	<div class="section">
		<div class="eyebrow">{t('beliefTitle')}</div>
		<div class="belief-row">
			<span class="belief-chip {beliefTone}">
				{#if view.belief.value === 'paid'}
					<svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true">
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
			{#if view.belief.evidence}
				<span class="ev-label">{t('evidenceLabel')}</span>
				<code class="code-chip">{view.belief.evidence}</code>
			{/if}
		</div>
		{#if view.belief.value !== 'none' && view.belief.confidence !== null}
			<div class="meta-row">
				<span>{t('confidenceLabel')}</span>
				<b>{view.belief.confidence.toFixed(2)}</b>
				{#if view.belief.source}
					<span class="sep">·</span>
					<span>{t('sourceLabel')}</span>
					<b>{t(provenanceKey(view.belief.source))}</b>
				{/if}
			</div>
		{/if}
	</div>

	<div class="section">
		<div class="eyebrow">{t('relationTitle', { name: view.relationship.targetName })}</div>
		{#if metrics.length > 0}
			<div class="metrics">
				{#each metrics as metric (metric.label)}
					<div class="metric">
						<div class="mlabel">
							<span>{metric.label}</span>
							<b>{formatValue(metric.value)}</b>
						</div>
						<div class="track" aria-hidden="true">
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

	<div class="section memories">
		<div class="eyebrow">{t('memoriesTitle')}</div>
		{#if view.memories.length > 0}
			{#each view.memories as memory (memory.id)}
				<div class="memrow">
					<code>{memory.id}</code>
					<span class="src">{t(provenanceKey(memory.provenance))}</span>
				</div>
			{/each}
		{:else}
			<p class="empty-inline">{t('noMemories')}</p>
		{/if}
	</div>

	{#if children}
		{@render children()}
	{/if}

	{#if showLabLink}
		<a
			class="cta"
			href={resolve(
				locale === 'en'
					? `/lab?engine=${engine}&run=${encodeURIComponent(runId)}&tick=${tick}&resident=${resident.id}&lang=en${mode === 'live' ? '&mode=live' : ''}`
					: `/lab?engine=${engine}&run=${encodeURIComponent(runId)}&tick=${tick}&resident=${resident.id}${mode === 'live' ? '&mode=live' : ''}`
			)}
		>
			{t('openInLab')}
			<svg width="16" height="16" viewBox="0 0 14 14" fill="none" aria-hidden="true">
				<path
					d="M2 7h10M8 3l4 4-4 4"
					stroke="currentColor"
					stroke-width="1.7"
					stroke-linecap="round"
					stroke-linejoin="round"
				/>
			</svg>
		</a>
	{/if}
</aside>

<style>
	.inspector {
		z-index: 6;
		border-radius: var(--radius-panel);
		padding: 22px 22px 20px;
		display: flex;
		flex-direction: column;
		gap: 17px;
		overflow-y: auto;
		width: 100%;
		height: 100%;
	}

	.insp-top {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 10px;
	}

	.mini-chip {
		font: 500 11px/1 var(--font-mono);
		color: var(--text);
		background: var(--panel-2);
		border: 1px solid var(--hair);
		padding: 5px 8px;
		border-radius: 6px;
		white-space: nowrap;
	}

	.identity {
		display: flex;
		align-items: center;
		gap: 13px;
	}

	.avatar {
		width: 56px;
		height: 56px;
		border-radius: 10px;
		border: 1px solid var(--border);
		image-rendering: pixelated;
		background: #122033;
		box-shadow: 0 6px 16px rgba(0, 0, 0, 0.25);
		object-fit: cover;
	}

	.name {
		font: 600 23px/1.1 var(--font-ui);
		letter-spacing: -0.015em;
	}

	.role {
		font: 500 12px/1.3 var(--font-ui);
		color: var(--muted);
		margin-top: 4px;
	}

	.quote {
		background: var(--panel-2);
		border: 1px solid var(--hair);
		border-radius: var(--radius-inner);
		padding: 15px 16px 14px;
	}

	.quote-eyebrow {
		color: var(--accent);
	}

	.quote p {
		font: 500 17px/1.45 var(--font-ui);
		letter-spacing: -0.008em;
		color: var(--text);
		margin: 9px 0;
	}

	.quote p.empty-copy {
		color: var(--muted);
		font-weight: 400;
	}

	.quote .attr {
		font: 500 11.5px/1.35 var(--font-mono);
		color: var(--muted);
	}

	.section {
		display: flex;
		flex-direction: column;
		gap: 9px;
	}

	.belief-row {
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
		border-radius: var(--radius-chip);
		border: 1px solid var(--hair);
		font: 600 12px/1 var(--font-mono);
		letter-spacing: 0.01em;
		white-space: nowrap;
	}

	.belief-chip.ok {
		background: var(--success-bg);
		border-color: var(--success-border);
		color: var(--success);
	}

	.belief-chip.info {
		background: color-mix(in srgb, var(--accent-2) 15%, transparent);
		border-color: color-mix(in srgb, var(--accent-2) 45%, transparent);
		color: var(--accent-2);
	}

	.belief-chip.warn {
		background: var(--accent-soft);
		border-color: color-mix(in srgb, var(--accent) 50%, transparent);
		color: var(--accent);
	}

	.belief-chip.none {
		background: var(--panel-2);
		color: var(--muted);
	}

	.ev-label {
		font: 500 11.5px/1 var(--font-ui);
		color: var(--muted);
		margin-left: 4px;
	}

	.code-chip {
		font: 500 11.5px/1 var(--font-mono);
		color: var(--text);
		background: var(--panel-2);
		border: 1px solid var(--hair);
		padding: 6px 8px;
		border-radius: 6px;
	}

	.meta-row {
		display: flex;
		align-items: center;
		gap: 6px;
		font: 500 11.5px/1.3 var(--font-ui);
		color: var(--muted);
	}

	.meta-row b {
		color: var(--text);
		font-family: var(--font-mono);
		font-weight: 500;
		font-size: 11.5px;
	}

	.meta-row .sep {
		opacity: 0.5;
		margin: 0 3px;
	}

	.metrics {
		display: flex;
		flex-direction: column;
		gap: 10px;
	}

	.metric {
		display: flex;
		flex-direction: column;
		gap: 5px;
	}

	.mlabel {
		display: flex;
		justify-content: space-between;
		align-items: baseline;
		font: 500 12.5px/1.2 var(--font-ui);
		color: var(--muted);
	}

	.mlabel b {
		font: 500 12px/1 var(--font-mono);
		color: var(--text);
	}

	.track {
		height: 6px;
		border-radius: var(--radius-pill);
		background: var(--panel-2);
		overflow: hidden;
		border: 1px solid var(--hair);
	}

	.track i {
		display: block;
		height: 100%;
		border-radius: var(--radius-pill);
	}

	.track i.negative {
		margin-left: auto;
		opacity: 0.85;
	}

	.metric:nth-child(1) .track i {
		background: var(--accent-2);
	}

	.metric:nth-child(2) .track i {
		background: var(--accent);
	}

	.metric:nth-child(3) .track i {
		background: var(--success);
	}

	.memories {
		gap: 0;
	}

	.memories .eyebrow {
		margin-bottom: 6px;
	}

	.memrow {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 8px;
		min-height: 31px;
		padding: 4px 0;
		border-bottom: 1px solid var(--hair);
	}

	.memrow:first-of-type {
		border-top: 1px solid var(--hair);
	}

	.memrow code {
		font: 500 11.5px/1.3 var(--font-mono);
		color: var(--text);
		overflow-wrap: anywhere;
	}

	.memrow .src {
		font: 500 10.5px/1 var(--font-mono);
		color: var(--muted);
		text-transform: uppercase;
		letter-spacing: 0.06em;
		flex: none;
	}

	.empty-inline {
		font: 500 12px/1.4 var(--font-ui);
		color: var(--muted);
	}

	.cta {
		margin-top: auto;
		min-height: 46px;
		border-radius: 10px;
		background: var(--accent);
		color: var(--accent-ink);
		font: 600 14px/1.2 var(--font-ui);
		padding: 0 16px;
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 10px;
		box-shadow: 0 10px 24px color-mix(in srgb, var(--accent) 28%, transparent);
		letter-spacing: -0.005em;
	}

	.cta:focus-visible {
		outline-color: var(--focus-ring);
		outline-offset: 3px;
	}

	@media (max-width: 920px) {
		.inspector {
			width: auto;
			height: auto;
			padding: 18px 16px 16px;
			gap: 15px;
			overflow: visible;
		}

		.cta {
			margin-top: 6px;
			min-height: 48px;
		}
	}
</style>
