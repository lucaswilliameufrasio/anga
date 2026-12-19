<script lang="ts">
	import { translate, type Locale } from '#lib/i18n';
	import { apiPost, EngineError } from '#lib/engine/client';
	import type { EngineId } from '#lib/engine/types';

	interface Props {
		locale: Locale;
		engine: EngineId;
		runId: string;
		agentId: string;
		currentTick: number;
		completed: boolean;
		others: Array<{ id: string; name: string }>;
		onupdated: () => void | Promise<void>;
	}

	let { locale, engine, runId, agentId, currentTick, completed, others, onupdated }: Props =
		$props();

	const blocked = $derived(completed || currentTick < 1);

	const t = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
		translate(locale, key, vars);

	let kind = $state<'say' | 'transfer'>('say');
	let to = $state('');
	let text = $state('');
	let amount = $state(100);
	let busy = $state(false);
	let feedback = $state<{ tone: 'ok' | 'error'; text: string } | null>(null);

	$effect(() => {
		if (!others.some((other) => other.id === to)) {
			to = others[0]?.id ?? '';
		}
	});

	function commandId(): string {
		return `cmd-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
	}

	async function submit() {
		if (busy || blocked || !to) return;
		feedback = null;
		if (kind === 'say' && !text.trim()) {
			feedback = { tone: 'error', text: t('participantCommandRejected') };
			return;
		}
		const numericAmount = Number(amount);
		if (kind === 'transfer' && (!Number.isInteger(numericAmount) || numericAmount < 1)) {
			feedback = { tone: 'error', text: t('participantTransferRejected') };
			return;
		}
		busy = true;
		try {
			const response = await apiPost<{ tick: number; accepted: boolean }>(
				engine,
				`runs/${encodeURIComponent(runId)}/commands`,
				{
					version: 1,
					run_id: runId,
					command_id: commandId(),
					agent_id: agentId,
					kind,
					to,
					...(kind === 'say' ? { text: text.trim() } : { amount: numericAmount })
				}
			);
			feedback = {
				tone: 'ok',
				text: t(kind === 'say' ? 'participantSayAccepted' : 'participantTransferAccepted', {
					tick: response.tick
				})
			};
			if (kind === 'say') text = '';
			await onupdated();
		} catch (error) {
			const status = error instanceof EngineError ? error.status : 0;
			const message = error instanceof EngineError ? error.message : String(error);
			let key: Parameters<typeof translate>[1] = 'participantCommandError';
			if (status === 403) key = 'participantForbidden';
			else if (status === 401) key = 'participantSessionExpired';
			else if (status === 404) key = 'participantRunMissing';
			else if (status === 409) {
				key = kind === 'transfer' ? 'participantTransferRejected' : 'participantCommandRejected';
			}
			feedback = {
				tone: 'error',
				text: key === 'participantCommandError' ? t(key, { message }) : t(key)
			};
		} finally {
			busy = false;
		}
	}
</script>

<section class="composer" aria-label={t('participantActions')}>
	<div class="eyebrow">{t('participantActions')}</div>
	{#if completed}
		<p class="hint">{t('participantRunCompleted')}</p>
	{:else if currentTick < 1}
		<p class="hint">{t('participantNeedsTick')}</p>
	{/if}
	<div class="kind-switch" role="group" aria-label={t('participantActions')}>
		<button
			type="button"
			class={kind === 'say' ? 'active' : ''}
			aria-pressed={kind === 'say'}
			disabled={busy}
			onclick={() => (kind = 'say')}
		>
			{t('participantMessage')}
		</button>
		<button
			type="button"
			class={kind === 'transfer' ? 'active' : ''}
			aria-pressed={kind === 'transfer'}
			disabled={busy}
			onclick={() => (kind = 'transfer')}
		>
			{t('participantTransfer')}
		</button>
	</div>
	{#if others.length === 0}
		<p class="hint">{t('participantNoOthers')}</p>
	{:else}
		<div class="field">
			<label for="participant-to">{t('participantRecipient')}</label>
			<select id="participant-to" bind:value={to} disabled={busy}>
				{#each others as other (other.id)}
					<option value={other.id}>{other.name}</option>
				{/each}
			</select>
		</div>
		{#if kind === 'say'}
			<div class="field">
				<label for="participant-text">{t('participantMessageLabel')}</label>
				<textarea id="participant-text" rows="2" maxlength="1000" bind:value={text} disabled={busy}
				></textarea>
			</div>
		{:else}
			<div class="field">
				<label for="participant-amount">{t('participantAmountLabel')}</label>
				<input
					id="participant-amount"
					type="number"
					min="1"
					step="1"
					bind:value={amount}
					disabled={busy}
				/>
			</div>
		{/if}
		<button class="send" type="button" disabled={busy || blocked} onclick={() => void submit()}>
			{busy ? t('participantSending') : t('participantSend')}
		</button>
	{/if}
	{#if feedback}
		<p class={`feedback ${feedback.tone}`} role={feedback.tone === 'error' ? 'alert' : 'status'}>
			{feedback.text}
		</p>
	{/if}
</section>

<style>
	.composer {
		display: flex;
		flex-direction: column;
		gap: 8px;
		padding-top: 13px;
		border-top: 1px solid var(--hair);
	}

	.hint {
		margin: 0;
		font: 500 11.5px/1.4 var(--font-ui);
		color: var(--muted);
	}

	.kind-switch {
		display: flex;
		gap: 2px;
		padding: 2px;
		border: 1px solid var(--hair);
		border-radius: 8px;
		background: var(--panel-2);
	}

	.kind-switch button {
		flex: 1;
		min-height: 44px;
		border: none;
		border-radius: 6px;
		background: transparent;
		color: var(--muted);
		font: 600 11.5px var(--font-ui);
	}

	.kind-switch button.active {
		background: var(--accent-soft);
		color: var(--text);
	}

	.field {
		display: flex;
		flex-direction: column;
		gap: 4px;
	}

	.field label {
		font: 600 10px/1.2 var(--font-mono);
		letter-spacing: 0.08em;
		text-transform: uppercase;
		color: var(--muted);
	}

	.field select,
	.field textarea,
	.field input {
		min-height: 44px;
		padding: 8px 10px;
		border: 1px solid var(--hair);
		border-radius: 8px;
		background: var(--panel);
		color: var(--text);
		font: 500 12.5px/1.35 var(--font-ui);
		width: 100%;
	}

	.field textarea {
		resize: vertical;
	}

	.send {
		min-height: 44px;
		border: none;
		border-radius: 9px;
		background: var(--accent);
		color: var(--accent-ink);
		font: 600 12.5px var(--font-ui);
	}

	.send:disabled {
		opacity: 0.55;
		cursor: not-allowed;
	}

	.feedback {
		margin: 0;
		padding: 7px 9px;
		border-radius: 8px;
		font: 500 11.5px/1.35 var(--font-ui);
	}

	.feedback.ok {
		background: var(--success-bg);
		border: 1px solid var(--success-border);
		color: var(--success);
	}

	.feedback.error {
		background: var(--accent-soft);
		border: 1px solid color-mix(in srgb, var(--accent) 45%, transparent);
		color: var(--text);
	}
</style>
