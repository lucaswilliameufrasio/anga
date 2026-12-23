<script lang="ts">
	import { translate, type Locale, type MessageKey } from '#lib/i18n';
	import { formatMicros, type Imbalance } from '#lib/engine/paired';

	interface Props {
		locale: Locale;
		data: Imbalance;
	}

	let { locale, data }: Props = $props();

	const t = (key: MessageKey, vars?: Record<string, string | number>) =>
		translate(locale, key, vars);

	const peak = $derived(
		Math.max(1, ...data.perTick.flatMap((row) => [row.python ?? 0, row.rust ?? 0]))
	);
	const verdict = $derived(
		data.slower === null
			? t('imbalanceEven')
			: t('imbalanceSlower', { engine: data.slower === 'python' ? 'Python' : 'Rust' })
	);
	const engines = $derived([
		{ id: 'python', label: 'Python', summary: data.python },
		{ id: 'rust', label: 'Rust', summary: data.rust }
	]);

	function height(value: number | null): string {
		if (value === null) return '0%';
		return `${Math.max(3, Math.round((value / peak) * 100))}%`;
	}
</script>

<section class="card imbalance" aria-labelledby="imbalance-title">
	<header class="card-head">
		<h2 id="imbalance-title">{t('imbalanceTitle')}</h2>
		<span class="ticks">
			{t('imbalanceTicks', { count: Math.max(data.python.count, data.rust.count) })}
		</span>
	</header>
	<p class="note">{t('imbalanceNote')}</p>
	<div class="ratio" data-testid="imbalance-ratio">
		<span>{t('imbalanceRatio')}</span>
		<b>{data.medianRatio === null ? '—' : `${data.medianRatio.toFixed(2)}×`}</b>
		<em>{data.medianRatio === null ? t('imbalanceEmpty') : verdict}</em>
	</div>
	<dl class="stats">
		{#each engines as engine (engine.id)}
			<div class={`engine ${engine.id}`}>
				<dt><i aria-hidden="true"></i>{engine.label}</dt>
				<dd>
					<span>{t('imbalanceMedian')}</span><b>{formatMicros(engine.summary.median_us)}</b>
				</dd>
				<dd><span>{t('imbalanceP95')}</span><b>{formatMicros(engine.summary.p95_us)}</b></dd>
				<dd><span>{t('imbalanceMax')}</span><b>{formatMicros(engine.summary.max_us)}</b></dd>
			</div>
		{/each}
	</dl>
	{#if data.perTick.length > 0}
		<div class="chart" role="img" aria-label={t('imbalanceChart')}>
			{#each data.perTick as row (row.tick)}
				<div
					class="tick"
					title={`tick ${row.tick} · Python ${formatMicros(row.python)} · Rust ${formatMicros(row.rust)}`}
				>
					<div class="bars">
						<span class="bar python" style:height={height(row.python)}></span>
						<span class="bar rust" style:height={height(row.rust)}></span>
					</div>
					<em>{row.tick}</em>
				</div>
			{/each}
		</div>
	{/if}
</section>

<style>
	.card {
		background: var(--panel);
		border: 1px solid var(--border);
		border-radius: var(--radius-panel);
		padding: 18px 20px;
		min-width: 0;
	}

	.card-head {
		display: flex;
		justify-content: space-between;
		align-items: baseline;
		gap: 12px;
	}

	.card-head h2 {
		margin: 0;
		font: 600 10.5px/1.2 var(--font-mono);
		letter-spacing: 0.11em;
		text-transform: uppercase;
		color: var(--faint);
	}

	.ticks {
		font: 500 11px var(--font-mono);
		color: var(--muted);
	}

	.note {
		margin: 8px 0 14px;
		color: var(--muted);
		font-size: 12.5px;
		line-height: 1.5;
	}

	.ratio {
		display: grid;
		grid-template-columns: 1fr auto;
		align-items: baseline;
		gap: 2px 12px;
		padding: 12px 14px;
		border-radius: 10px;
		background: var(--panel-2);
		border: 1px solid var(--border);
	}

	.ratio span {
		font-size: 12px;
		color: var(--muted);
	}

	.ratio b {
		font: 600 22px var(--font-mono);
		grid-row: span 2;
		align-self: center;
	}

	.ratio em {
		font-style: normal;
		font: 500 11.5px var(--font-mono);
		color: var(--text);
	}

	.stats {
		margin: 12px 0 0;
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 10px;
	}

	.engine {
		padding: 10px 12px;
		border-radius: 10px;
		border: 1px solid var(--border);
	}

	.engine.python {
		background: var(--py-soft);
	}

	.engine.rust {
		background: var(--rust-soft);
	}

	dt {
		font: 600 12.5px var(--font-ui);
		display: flex;
		align-items: center;
		gap: 7px;
		margin-bottom: 6px;
	}

	dt i {
		width: 8px;
		height: 8px;
		border-radius: 50%;
	}

	.python dt i,
	.bar.python {
		background: var(--py);
	}

	.rust dt i,
	.bar.rust {
		background: var(--rust);
	}

	dd {
		margin: 0;
		display: flex;
		justify-content: space-between;
		font-size: 12px;
		line-height: 1.7;
	}

	dd span {
		color: var(--muted);
	}

	dd b {
		font: 500 12px var(--font-mono);
	}

	.chart {
		margin-top: 14px;
		height: 120px;
		display: flex;
		align-items: stretch;
		gap: 4px;
		overflow-x: auto;
		padding-bottom: 2px;
	}

	.tick {
		flex: 1 0 16px;
		display: flex;
		flex-direction: column;
		gap: 4px;
	}

	.bars {
		flex: 1;
		display: flex;
		align-items: flex-end;
		gap: 2px;
		border-bottom: 1px solid var(--border-2);
	}

	.bar {
		flex: 1;
		border-radius: 3px 3px 0 0;
		min-width: 4px;
	}

	.tick em {
		font: 400 10px var(--font-mono);
		font-style: normal;
		color: var(--faint);
		text-align: center;
	}

	@media (max-width: 640px) {
		.card {
			padding: 16px 14px;
		}
	}
</style>
