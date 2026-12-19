<script lang="ts">
	import { resolve } from '$app/paths';
	import { translate, type Locale } from '#lib/i18n';
	import { residentName, isResidentId } from '#lib/data/jandaia';
	import { auth } from '#lib/auth.svelte';

	interface Props {
		locale: Locale;
	}

	let { locale }: Props = $props();

	const t = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
		translate(locale, key, vars);

	const visible = $derived(auth.mode === 'oidc' && auth.authenticated && auth.user !== null);
	const displayName = $derived(auth.user?.name || auth.user?.email || auth.user?.sub || '—');
	const roleLabel = $derived(
		auth.membership?.role === 'participant'
			? `${t('roleParticipant')}${isResidentId(auth.membership.agentId) ? ` · ${residentName(auth.membership.agentId)}` : ''}`
			: t('roleEvaluator')
	);
	const initial = $derived((displayName.trim()[0] ?? '?').toUpperCase());
</script>

{#if visible}
	<div class="auth-chip glass" role="group" aria-label={t('authLabel')}>
		<span class="auth-avatar" aria-hidden="true">{initial}</span>
		<span class="auth-who">
			<b>{displayName}</b>
			<em>{roleLabel}</em>
		</span>
		{#if auth.membership?.role === 'evaluator'}
			<a class="auth-members" href={resolve('/admin/members')}>{t('membersLink')}</a>
		{/if}
		<form method="POST" action="/auth/logout">
			<button type="submit" class="auth-signout">{t('signOut')}</button>
		</form>
	</div>
{/if}

<style>
	.auth-chip {
		height: 50px;
		padding: 0 6px 0 8px;
		border-radius: var(--radius-panel);
		display: flex;
		align-items: center;
		gap: 9px;
		white-space: nowrap;
	}

	.auth-avatar {
		width: 32px;
		height: 32px;
		border-radius: 50%;
		display: grid;
		place-items: center;
		background: var(--accent-soft);
		color: var(--accent);
		font: 600 13px var(--font-ui);
		border: 1px solid var(--border);
	}

	.auth-who {
		display: flex;
		flex-direction: column;
		gap: 2px;
		min-width: 0;
		max-width: 180px;
	}

	.auth-who b {
		font: 600 11.5px/1.1 var(--font-ui);
		color: var(--text);
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.auth-who em {
		font: 500 10px/1.1 var(--font-mono);
		font-style: normal;
		color: var(--muted);
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.auth-members {
		min-height: 44px;
		min-width: 44px;
		padding: 0 9px;
		border-radius: 10px;
		border: 1px solid transparent;
		color: var(--muted);
		font: 500 11.5px var(--font-ui);
		display: inline-flex;
		align-items: center;
		justify-content: center;
		white-space: nowrap;
	}

	.auth-members:hover {
		color: var(--text);
		border-color: var(--border);
	}

	.auth-signout {
		height: 44px;
		min-width: 44px;
		padding: 0 11px;
		border-radius: 10px;
		border: 1px solid var(--border);
		background: var(--panel-2);
		color: var(--text);
		font: 500 11.5px var(--font-ui);
	}

	.auth-signout:hover {
		border-color: var(--accent);
		color: var(--accent);
	}

	@media (max-width: 760px) {
		.auth-who {
			display: none;
		}

		.auth-chip {
			padding: 0 4px;
			gap: 4px;
		}
	}
</style>
