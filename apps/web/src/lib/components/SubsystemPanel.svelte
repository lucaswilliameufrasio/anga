<script lang="ts">
	import type { MessageKey } from '#lib/i18n';
	import type { SubsystemPanelModel } from '#lib/subsystems/model';

	interface Props {
		panels: SubsystemPanelModel[];
		inactive: string[];
		tick: number;
		t: (key: MessageKey, vars?: Record<string, string | number>) => string;
	}

	let { panels, inactive, tick, t }: Props = $props();
</script>

<section class="panel detail-card subsystems-card" aria-labelledby="subsystems-title">
	<div class="panel-head">
		<div class="panel-title" id="subsystems-title">{t('subsystemsTitle')}</div>
		<div class="panel-meta">{t('societyMeta', { tick })}</div>
	</div>
	{#if inactive.length > 0}
		<p class="inactive-note" role="status">
			{t('inactiveResidents', { names: inactive.join(', ') })}
		</p>
	{/if}
	<div class="subsystem-grid">
		{#each panels as panel (panel.name)}
			<article class={`subsystem${panel.enabled ? '' : ' off'}`} data-subsystem={panel.name}>
				<header class="subsystem-head">
					<h3>{panel.title}</h3>
					<span class={`status-chip${panel.enabled ? ' on' : ''}`}>
						{panel.enabled ? t('subsystemEnabled') : t('subsystemDisabled')}
					</span>
				</header>
				{#if !panel.enabled}
					<p class="subsystem-copy">{t('subsystemDisabledNote')}</p>
				{:else}
					{#if panel.description}
						<p class="subsystem-copy">{panel.description}</p>
					{/if}
					{#each panel.sections as section (section.id)}
						<div class="subsystem-section">
							<div class="mini-label">{section.title}</div>
							{#if section.rows.length === 0}
								<p class="empty-inline">{t('subsystemNone')}</p>
							{/if}
							{#each section.rows as row (row.id)}
								<div class={`subsystem-row${row.tone ? ` ${row.tone}` : ''}`}>
									<span class="row-label">{row.label}</span>
									{#if row.value}<code class="row-value">{row.value}</code>{/if}
									{#if row.meter !== undefined && row.meter !== null}
										<span class="meter" aria-hidden="true">
											<span style={`width: ${Math.round(row.meter * 100)}%`}></span>
										</span>
									{/if}
									{#if row.detail}<em class="row-detail">{row.detail}</em>{/if}
								</div>
							{/each}
						</div>
					{/each}
					<div class="subsystem-section">
						<div class="mini-label">{t('subsystemEventsLabel')}</div>
						{#if panel.events.length === 0}
							<p class="empty-inline">{t('subsystemNoEvents')}</p>
						{:else}
							<ol class="subsystem-events">
								{#each panel.events as event (event.id)}
									<li>
										<em>{t('tickChip', { tick: event.tick })}</em>
										<span>{event.line}</span>
									</li>
								{/each}
							</ol>
						{/if}
					</div>
				{/if}
			</article>
		{/each}
	</div>
</section>

<style>
	/* Same frame as the Lab's other detail cards (their styles are page-scoped). */
	.subsystems-card {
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

	@media (max-width: 920px) {
		.subsystems-card {
			padding: 14px;
		}

		.panel-head {
			flex-wrap: wrap;
			gap: 6px;
		}
	}

	.inactive-note {
		margin: 8px 0 0;
		font: 500 12px/1.4 var(--font-ui);
		color: var(--muted);
	}

	.subsystem-grid {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
		gap: 12px;
		margin-top: 10px;
	}

	.subsystem {
		display: flex;
		flex-direction: column;
		gap: 10px;
		min-width: 0;
		padding: 12px;
		border: 1px solid var(--border);
		border-radius: 10px;
		background: var(--panel-2);
	}

	.subsystem.off {
		border-style: dashed;
		background: transparent;
	}

	.subsystem-head {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 8px;
	}

	.subsystem-head h3 {
		margin: 0;
		font: 600 14px/1.2 var(--font-ui);
		color: var(--text);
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

	.status-chip.on {
		border-color: var(--accent);
		background: var(--accent-soft);
		color: var(--text);
	}

	.subsystem-copy {
		margin: 0;
		font: 500 12px/1.45 var(--font-ui);
		color: var(--muted);
	}

	.mini-label {
		font: 600 10.5px/1.2 var(--font-mono);
		letter-spacing: 0.11em;
		text-transform: uppercase;
		color: var(--faint);
		margin-bottom: 6px;
	}

	.empty-inline {
		margin: 0;
		font: 500 12px/1.4 var(--font-ui);
		color: var(--muted);
	}

	.subsystem-row {
		display: grid;
		grid-template-columns: minmax(0, 1fr) auto;
		align-items: center;
		gap: 2px 10px;
		padding: 4px 0;
		font: 500 12px/1.35 var(--font-ui);
		color: var(--muted);
	}

	.row-label {
		color: var(--text);
		overflow-wrap: anywhere;
	}

	.row-value {
		font: 600 11px/1.2 var(--font-mono);
		color: var(--text);
	}

	.meter {
		grid-column: 1 / -1;
		display: block;
		height: 6px;
		border-radius: 999px;
		background: var(--border);
		overflow: hidden;
	}

	.meter span {
		display: block;
		height: 100%;
		border-radius: inherit;
		background: var(--accent);
	}

	.row-detail {
		grid-column: 1 / -1;
		font: 500 10.5px/1.3 var(--font-mono);
		font-style: normal;
		color: var(--faint);
	}

	.subsystem-row.muted .row-label {
		color: var(--muted);
	}

	.subsystem-events {
		margin: 0;
		padding: 0;
		list-style: none;
		display: flex;
		flex-direction: column;
		gap: 6px;
	}

	.subsystem-events li {
		display: flex;
		gap: 8px;
		align-items: baseline;
		font: 500 12px/1.4 var(--font-ui);
		color: var(--muted);
	}

	.subsystem-events em {
		flex: none;
		font: 500 10.5px/1.2 var(--font-mono);
		font-style: normal;
		color: var(--faint);
	}
</style>
