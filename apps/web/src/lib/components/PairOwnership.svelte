<script lang="ts">
	import { translate, type Locale, type MessageKey } from '#lib/i18n';
	import type { Owner, OwnershipRow, ReplyRecord } from '#lib/engine/paired';

	interface Props {
		locale: Locale;
		rows: OwnershipRow[];
		replies: ReplyRecord[];
		names: Record<string, string>;
		busyAgent: string | null;
		canClaim: boolean;
		error: string | null;
		onclaim: (agentId: string) => void;
		onrelease: (agentId: string) => void;
	}

	let { locale, rows, replies, names, busyAgent, canClaim, error, onclaim, onrelease }: Props =
		$props();

	const t = (key: MessageKey, vars?: Record<string, string | number>) =>
		translate(locale, key, vars);

	const OWNER_KEYS: Record<Owner, MessageKey> = {
		human: 'ownerHuman',
		model: 'ownerModel',
		policy: 'ownerPolicy'
	};

	const name = (id: string) => names[id] ?? id;
	const humanHeld = $derived(rows.some((row) => row.python?.owner === 'human'));

	function detail(row: OwnershipRow): string {
		const resident = row.python ?? row.rust;
		if (!resident) return '—';
		if (resident.owner === 'human') return resident.controller ?? '';
		if (resident.owner === 'model') return `${resident.provider ?? ''} · ${resident.mode ?? ''}`;
		return '';
	}

	function replyText(record: ReplyRecord): string {
		const vars = {
			responder: name(record.responder),
			asker: name(record.asker),
			tick: record.tick
		};
		if (record.kind === 'reply_awaiting') return t('replyAwaiting', vars);
		return record.outcome === 'answered' ? t('replyAnswered', vars) : t('replyUnanswered', vars);
	}
</script>

<section class="card ownership" aria-labelledby="ownership-title">
	<header class="card-head">
		<h2 id="ownership-title">{t('ownershipTitle')}</h2>
	</header>
	<p class="note">{t('ownershipNote')}</p>
	<div class="table" role="table" aria-label={t('ownershipTitle')}>
		<div class="row head" role="row">
			<span role="columnheader">{t('ownershipResident')}</span>
			<span role="columnheader"><i class="dot p" aria-hidden="true"></i>Python</span>
			<span role="columnheader"><i class="dot r" aria-hidden="true"></i>Rust</span>
			<span role="columnheader" class="sr-only">{t('ownershipClaim')}</span>
		</div>
		{#each rows as row (row.agentId)}
			<div class="row" role="row" data-agent={row.agentId}>
				<span role="cell" class="who">
					<b>{name(row.agentId)}</b>
					<em>{detail(row)}</em>
				</span>
				{#each [row.python, row.rust] as resident, index (index)}
					<span role="cell">
						{#if resident}
							<span class={`owner ${resident.owner}`} data-owner={resident.owner}>
								{t(OWNER_KEYS[resident.owner])}
							</span>
						{:else}
							<span class="owner missing">—</span>
						{/if}
					</span>
				{/each}
				<span role="cell" class="act">
					{#if !row.match}
						<span class="mismatch">{t('ownershipMismatch')}</span>
					{/if}
					{#if row.python?.owner === 'human'}
						<button
							type="button"
							class="mini-btn"
							disabled={busyAgent !== null}
							aria-label={t('ownershipReleaseAria', { name: name(row.agentId) })}
							onclick={() => onrelease(row.agentId)}
						>
							{t('ownershipRelease')}
						</button>
					{:else}
						<button
							type="button"
							class="mini-btn"
							disabled={busyAgent !== null || !canClaim || humanHeld}
							aria-label={t('ownershipClaimAria', { name: name(row.agentId) })}
							onclick={() => onclaim(row.agentId)}
						>
							{t('ownershipClaim')}
						</button>
					{/if}
				</span>
			</div>
		{/each}
	</div>
	{#if error}
		<p class="error" role="alert">{error}</p>
	{/if}
	<h3>{t('repliesTitle')}</h3>
	{#if replies.length === 0}
		<p class="empty">{t('repliesEmpty')}</p>
	{:else}
		<ul class="replies">
			{#each replies as record (record.id)}
				<li class={record.kind === 'reply_awaiting' ? 'awaiting' : record.outcome}>
					{replyText(record)}
				</li>
			{/each}
		</ul>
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

	.card-head h2,
	h3 {
		margin: 0;
		font: 600 10.5px/1.2 var(--font-mono);
		letter-spacing: 0.11em;
		text-transform: uppercase;
		color: var(--faint);
	}

	h3 {
		margin-top: 18px;
	}

	.note {
		margin: 8px 0 14px;
		color: var(--muted);
		font-size: 12.5px;
		line-height: 1.5;
	}

	.table {
		display: grid;
		gap: 2px;
	}

	.row {
		display: grid;
		grid-template-columns: minmax(0, 1.6fr) minmax(0, 1fr) minmax(0, 1fr) minmax(0, 1.2fr);
		align-items: center;
		gap: 10px;
		padding: 9px 10px;
		border-radius: 8px;
		background: var(--panel-2);
	}

	.row.head {
		background: transparent;
		padding-block: 4px;
		font: 500 10.5px var(--font-mono);
		text-transform: uppercase;
		letter-spacing: 0.08em;
		color: var(--faint);
	}

	.row.head span {
		display: inline-flex;
		align-items: center;
		gap: 6px;
	}

	.who {
		display: grid;
		gap: 2px;
		min-width: 0;
	}

	.who b {
		font-weight: 600;
		font-size: 13.5px;
	}

	.who em {
		font: 400 11px var(--font-mono);
		font-style: normal;
		color: var(--faint);
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.dot {
		width: 8px;
		height: 8px;
		border-radius: 50%;
		display: inline-block;
	}

	.dot.p {
		background: var(--py);
	}

	.dot.r {
		background: var(--rust);
	}

	.owner {
		display: inline-flex;
		align-items: center;
		height: 22px;
		padding: 0 8px;
		border-radius: var(--radius-pill);
		font: 600 11px var(--font-mono);
		border: 1px solid var(--border-2);
	}

	.owner.human {
		color: var(--warm);
		border-color: color-mix(in srgb, var(--warm) 55%, transparent);
		background: color-mix(in srgb, var(--warm) 12%, transparent);
	}

	.owner.model {
		color: var(--cyan);
		border-color: color-mix(in srgb, var(--cyan) 55%, transparent);
		background: color-mix(in srgb, var(--cyan) 12%, transparent);
	}

	.owner.policy {
		color: var(--muted);
	}

	.act {
		display: flex;
		justify-content: flex-end;
		align-items: center;
		gap: 8px;
		flex-wrap: wrap;
	}

	.mismatch {
		font: 600 10.5px var(--font-mono);
		color: var(--warm);
	}

	.mini-btn {
		height: 28px;
		padding: 0 10px;
		border-radius: 7px;
		border: 1px solid var(--border-2);
		background: transparent;
		color: var(--text);
		font: 600 11.5px var(--font-ui);
	}

	.mini-btn:hover:not(:disabled) {
		background: var(--panel);
	}

	.mini-btn:disabled {
		opacity: 0.45;
		cursor: not-allowed;
	}

	.error {
		margin: 10px 0 0;
		color: var(--warm);
		font-size: 12.5px;
	}

	.empty {
		margin: 8px 0 0;
		color: var(--muted);
		font-size: 12.5px;
	}

	.replies {
		list-style: none;
		margin: 8px 0 0;
		padding: 0;
		display: grid;
		gap: 6px;
	}

	.replies li {
		font-size: 12.5px;
		padding: 7px 10px;
		border-radius: 8px;
		border-left: 3px solid var(--border-2);
		background: var(--panel-2);
	}

	.replies li.awaiting {
		border-left-color: var(--warm);
	}

	.replies li.answered {
		border-left-color: var(--success);
	}

	.replies li.unanswered {
		border-left-color: var(--accent);
	}

	.sr-only {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip: rect(0 0 0 0);
		white-space: nowrap;
	}

	@media (max-width: 640px) {
		.card {
			padding: 16px 14px;
		}

		.row {
			grid-template-columns: minmax(0, 1fr) auto auto;
			row-gap: 8px;
		}

		.row.head span:last-child {
			display: none;
		}

		.act {
			grid-column: 1 / -1;
			justify-content: flex-start;
		}
	}
</style>
