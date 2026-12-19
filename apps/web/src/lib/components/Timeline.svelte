<script lang="ts">
	import { translate, type Locale } from '#lib/i18n';

	interface Props {
		locale: Locale;
		tick: number;
		currentTick: number;
		lastTick: number;
		completed: boolean;
		onselect: (tick: number) => void;
	}

	let { locale, tick, currentTick, lastTick, completed, onselect }: Props = $props();
	let playing = $state(false);

	const ticks = $derived(Array.from({ length: lastTick + 1 }, (_, index) => index));
	const maxSelectable = $derived(Math.min(currentTick, lastTick));

	$effect(() => {
		if (!playing) return;
		const timer = window.setInterval(() => {
			if (tick >= maxSelectable) {
				playing = false;
				return;
			}
			const next = tick + 1;
			onselect(next);
			if (next >= maxSelectable) {
				playing = false;
			}
		}, 700);
		return () => window.clearInterval(timer);
	});

	function togglePlay() {
		if (!playing && tick >= maxSelectable) {
			onselect(0);
		}
		playing = !playing;
	}

	function select(next: number) {
		if (next > maxSelectable) return;
		playing = false;
		onselect(next);
	}
</script>

<footer class="timeline glass" aria-label={translate(locale, 'timelineAria')}>
	<button
		class="play"
		type="button"
		aria-label={translate(locale, playing ? 'pause' : 'play')}
		aria-pressed={playing}
		onclick={togglePlay}
	>
		{#if playing}
			<svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
				<rect x="3" y="2" width="3" height="10" rx="0.6" fill="currentColor" />
				<rect x="8" y="2" width="3" height="10" rx="0.6" fill="currentColor" />
			</svg>
		{:else}
			<svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
				<path d="M3.5 2.2 11.4 7l-7.9 4.8V2.2Z" fill="currentColor" />
			</svg>
		{/if}
	</button>

	<div class="ticks" role="group" aria-label={translate(locale, 'timelineAria')}>
		{#each ticks as value (value)}
			<button
				type="button"
				class={`tick${value < tick ? ' done' : ''}${value === tick ? ' active' : ''}${value > maxSelectable ? ' disabled' : ''}`}
				disabled={value > maxSelectable}
				aria-label={translate(locale, 'tickAria', { tick: value })}
				aria-pressed={value === tick}
				onclick={() => select(value)}
			>
				<i aria-hidden="true"></i>
				<span>{value}</span>
			</button>
		{/each}
	</div>

	<div class="tl-status">
		<span class="mono">{translate(locale, 'timelineStatus', { tick, last: lastTick })}</span>
		<span class="tl-chip">
			<svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true">
				<path
					d="M2.2 6.3 4.8 8.9 9.8 3.4"
					stroke="currentColor"
					stroke-width="1.9"
					stroke-linecap="round"
					stroke-linejoin="round"
				/>
			</svg>
			{translate(locale, completed ? 'completed' : 'replay')}
		</span>
	</div>
</footer>

<style>
	.timeline {
		width: 100%;
		height: 100%;
		min-height: 60px;
		z-index: 6;
		border-radius: var(--radius-panel);
		display: flex;
		align-items: center;
		gap: 15px;
		padding: 0 14px;
	}

	.play {
		width: 38px;
		height: 38px;
		border-radius: 50%;
		border: none;
		background: var(--accent);
		color: var(--accent-ink);
		display: flex;
		align-items: center;
		justify-content: center;
		flex: none;
		padding-left: 2px;
	}

	.play:focus-visible {
		outline-color: var(--focus-ring);
		outline-offset: 3px;
	}

	.ticks {
		flex: 1;
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 2px;
		height: 40px;
		min-width: 0;
	}

	.tick {
		display: flex;
		flex-direction: column;
		align-items: center;
		justify-content: center;
		gap: 4px;
		min-width: 28px;
		height: 38px;
		padding: 2px 4px;
		border-radius: 8px;
		border: 1px solid transparent;
		background: transparent;
		color: inherit;
	}

	.tick i {
		width: 5px;
		height: 5px;
		border-radius: 50%;
		background: var(--muted);
		opacity: 0.55;
		display: block;
	}

	.tick span {
		font: 500 11.5px/1 var(--font-mono);
		color: var(--muted);
	}

	.tick.done i {
		opacity: 0.95;
		background: var(--text);
	}

	.tick.active {
		background: var(--accent-soft);
		border-color: color-mix(in srgb, var(--accent) 55%, transparent);
	}

	.tick.active i {
		background: var(--accent);
		opacity: 1;
		box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 25%, transparent);
	}

	.tick.active span {
		color: var(--accent-ink);
		background: var(--accent);
		padding: 2px 6px;
		border-radius: 5px;
		font-weight: 600;
	}

	.tick:hover:not(.active):not(.disabled) {
		background: var(--panel-2);
	}

	.tick.disabled {
		opacity: 0.35;
		cursor: not-allowed;
	}

	.tl-status {
		display: flex;
		align-items: center;
		gap: 10px;
		padding-left: 14px;
		border-left: 1px solid var(--hair);
		flex: none;
	}

	.mono {
		font: 500 11.5px/1 var(--font-mono);
		color: var(--muted);
		letter-spacing: 0.01em;
	}

	.tl-chip {
		display: inline-flex;
		align-items: center;
		gap: 5px;
		height: 26px;
		padding: 0 9px;
		border-radius: var(--radius-chip);
		background: var(--success-bg);
		border: 1px solid var(--success-border);
		color: var(--success);
		font: 600 11px/1 var(--font-ui);
	}

	@media (max-width: 920px) {
		.timeline {
			width: 100%;
			height: auto;
			min-height: 56px;
			padding: 8px 10px;
			gap: 10px;
		}

		.play {
			width: 44px;
			height: 44px;
		}

		.ticks {
			display: grid;
			grid-template-columns: repeat(auto-fit, minmax(44px, 1fr));
			gap: 4px;
			height: auto;
			overflow: visible;
			flex: 1;
			min-width: 0;
		}

		.tick {
			flex: none;
			width: 100%;
			min-width: 44px;
			height: 44px;
			padding: 2px 4px;
		}

		.tick span {
			font-size: 11px;
		}

		.tl-status {
			display: none;
		}
	}
</style>
