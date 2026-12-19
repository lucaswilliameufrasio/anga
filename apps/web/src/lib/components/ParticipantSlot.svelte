<script lang="ts">
	import { translate, type Locale } from '#lib/i18n';
	import { apiPost, EngineError } from '#lib/engine/client';
	import type { EngineId, SlotRow } from '#lib/engine/types';
	import { auth } from '#lib/auth.svelte';

	interface Props {
		locale: Locale;
		engine: EngineId;
		runId: string;
		agentId: string;
		currentTick: number;
		completed: boolean;
		slots: SlotRow[];
		onupdated: () => void | Promise<void>;
	}

	let { locale, engine, runId, agentId, currentTick, completed, slots, onupdated }: Props =
		$props();

	const t = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
		translate(locale, key, vars);

	const slot = $derived(slots.find((item) => item.agent_id === agentId) ?? null);
	let busy = $state<'claim' | 'release' | null>(null);
	let feedback = $state<{ tone: 'ok' | 'error'; text: string } | null>(null);

	async function claim() {
		if (busy || completed || slot) return;
		busy = 'claim';
		feedback = null;
		try {
			const response = await apiPost<{ tick: number }>(
				engine,
				`runs/${encodeURIComponent(runId)}/slots/claim`,
				{
					version: 1,
					run_id: runId,
					agent_id: agentId,
					controller: auth.user?.sub ?? 'participant'
				}
			);
			feedback = {
				tone: 'ok',
				text: t('participantSlotClaimed', { agent: agentId, tick: response.tick })
			};
			await onupdated();
		} catch (error) {
			const status = error instanceof EngineError ? error.status : 0;
			if (status === 409) {
				feedback = { tone: 'error', text: t('participantSlotClaimedByOther') };
			} else {
				const message = error instanceof EngineError ? error.message : String(error);
				feedback = { tone: 'error', text: t('participantSlotClaimError', { message }) };
			}
		} finally {
			busy = null;
		}
	}

	async function handBack() {
		if (busy) return;
		busy = 'release';
		feedback = null;
		try {
			const response = await fetch('/api/participant/hand-back', {
				method: 'POST',
				headers: { 'content-type': 'application/json' },
				credentials: 'same-origin',
				body: JSON.stringify({ engine, run_id: runId })
			});
			if (!response.ok) {
				const data = (await response.json().catch(() => ({}))) as { error?: string };
				throw new Error(data.error ?? String(response.status));
			}
			window.location.assign('/');
		} catch (error) {
			const message = error instanceof Error ? error.message : String(error);
			feedback = { tone: 'error', text: t('participantSlotHandBackError', { message }) };
		} finally {
			busy = null;
		}
	}
</script>

<section class="slot" aria-label={t('participantSlotTitle')}>
	<div class="eyebrow">{t('participantSlotTitle')}</div>
	{#if slot}
		<p class="state" role="status">
			{t('participantSlotClaimed', { agent: agentId, tick: slot.claimed_tick })}
		</p>
	{:else}
		<p class="hint">{t('participantSlotFree')}</p>
	{/if}
	<div class="actions">
		{#if !slot}
			<button
				class="claim"
				type="button"
				disabled={busy !== null || completed}
				onclick={() => void claim()}
			>
				{busy === 'claim' ? t('participantSlotClaiming') : t('participantSlotClaim')}
			</button>
		{/if}
		<button class="handback" type="button" disabled={busy !== null} onclick={() => void handBack()}>
			{busy === 'release' ? t('participantSlotHandingBack') : t('participantSlotHandBack')}
		</button>
	</div>
	{#if feedback}
		<p class={`feedback ${feedback.tone}`} role={feedback.tone === 'error' ? 'alert' : 'status'}>
			{feedback.text}
		</p>
	{/if}
	<p class="tick">tick {currentTick}</p>
</section>

<style>
	.slot {
		display: flex;
		flex-direction: column;
		gap: 8px;
		padding-top: 13px;
		border-top: 1px solid var(--hair);
	}

	.hint,
	.state,
	.tick {
		margin: 0;
		font: 500 11.5px/1.4 var(--font-ui);
		color: var(--muted);
	}

	.tick {
		display: none;
	}

	.actions {
		display: flex;
		gap: 8px;
		flex-wrap: wrap;
	}

	.actions button {
		flex: 1;
		min-height: 44px;
		border-radius: 9px;
		font: 600 12px var(--font-ui);
		padding: 0 10px;
	}

	.claim {
		border: none;
		background: var(--accent);
		color: var(--accent-ink);
	}

	.handback {
		border: 1px solid var(--hair);
		background: var(--panel-2);
		color: var(--text);
	}

	.actions button:disabled {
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
