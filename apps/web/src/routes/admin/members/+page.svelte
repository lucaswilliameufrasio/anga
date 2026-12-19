<script lang="ts">
	import { onMount } from 'svelte';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { localeFromUrl, translate, type MessageKey } from '#lib/i18n';
	import BrandMark from '#lib/components/BrandMark.svelte';
	import AuthChip from '#lib/components/AuthChip.svelte';

	interface Member {
		sub: string;
		role: 'evaluator' | 'participant';
		agentId: string | null;
		runs: string[] | null;
	}

	const locale = $derived(localeFromUrl(page.url));
	const t = (key: MessageKey, vars?: Record<string, string | number>) =>
		translate(locale, key, vars);

	let members = $state<Member[]>([]);
	let self = $state<string | null>(null);
	let store = $state<'file' | 'sqlite' | null>(null);
	let loading = $state(true);
	let error = $state('');
	let message = $state('');
	let saving = $state(false);
	let removing = $state<string | null>(null);
	let editing = $state<string | null>(null);
	let sub = $state('');
	let role = $state<'evaluator' | 'participant'>('participant');
	let agentId = $state('carlos');
	let runsText = $state('fd-receipt-py, fd-receipt-rs');

	let mfaRequired = $state(false);

	const subPattern = /^[A-Za-z0-9._~-]{1,128}$/;

	$effect(() => {
		document.documentElement.lang = locale === 'en' ? 'en' : 'pt-BR';
		document.title = t('adminMembersTitle');
	});

	async function load() {
		loading = true;
		error = '';
		try {
			const response = await fetch('/api/admin/members', {
				headers: { accept: 'application/json' },
				credentials: 'same-origin'
			});
			const data = (await response.json().catch(() => ({}))) as {
				members?: Member[];
				self?: string | null;
				store?: 'file' | 'sqlite';
				error?: string;
			};
			if (!response.ok) {
				if (data.error === 'mfa_required') {
					mfaRequired = true;
					error = '';
				} else {
					error = t('adminError', { message: data.error ?? String(response.status) });
				}
				members = [];
				return;
			}
			mfaRequired = false;
			members = data.members ?? [];
			self = data.self ?? null;
			store = data.store ?? null;
		} catch {
			error = t('adminError', { message: 'network' });
		} finally {
			loading = false;
		}
	}

	function parseRuns(value: string): string[] {
		const result = value
			.split(/[\s,]+/)
			.map((item) => item.trim())
			.filter(Boolean);
		return [...new Set(result)];
	}

	function resetForm() {
		editing = null;
		sub = '';
		role = 'participant';
		agentId = 'carlos';
		runsText = 'fd-receipt-py, fd-receipt-rs';
		error = '';
	}

	function startEdit(member: Member) {
		message = '';
		error = '';
		editing = member.sub;
		sub = member.sub;
		role = member.role;
		agentId = member.agentId ?? 'carlos';
		runsText = member.runs?.join(', ') ?? '';
	}

	async function saveMember(event: SubmitEvent) {
		event.preventDefault();
		if (saving) return;
		message = '';
		error = '';
		const cleanSub = editing ?? sub.trim();
		if (!subPattern.test(cleanSub)) {
			error = t('adminInvalidSub');
			return;
		}
		const parsedRuns = parseRuns(runsText);
		if (role === 'participant' && (!agentId.trim() || parsedRuns.length === 0)) {
			error = t('adminInvalidParticipant');
			return;
		}
		const body =
			role === 'participant'
				? { role, agentId: agentId.trim(), runs: parsedRuns }
				: { role: 'evaluator' };
		saving = true;
		try {
			const response = await fetch(`/api/admin/members/${encodeURIComponent(cleanSub)}`, {
				method: 'PUT',
				headers: { 'content-type': 'application/json' },
				credentials: 'same-origin',
				body: JSON.stringify(body)
			});
			const data = (await response.json().catch(() => ({}))) as { error?: string };
			if (!response.ok) {
				error = t('adminError', { message: data.error ?? String(response.status) });
				return;
			}
			message = t('adminSaved');
			resetForm();
			await load();
		} catch {
			error = t('adminError', { message: 'network' });
		} finally {
			saving = false;
		}
	}

	async function removeMember(member: Member) {
		if (removing) return;
		if (!window.confirm(t('adminConfirmRemove', { sub: member.sub }))) return;
		message = '';
		error = '';
		removing = member.sub;
		try {
			const response = await fetch(`/api/admin/members/${encodeURIComponent(member.sub)}`, {
				method: 'DELETE',
				credentials: 'same-origin'
			});
			const data = (await response.json().catch(() => ({}))) as { error?: string };
			if (!response.ok) {
				error = t('adminError', { message: data.error ?? String(response.status) });
				return;
			}
			message = t('adminRemoved');
			if (editing === member.sub) resetForm();
			await load();
		} catch {
			error = t('adminError', { message: 'network' });
		} finally {
			removing = null;
		}
	}

	onMount(() => {
		void load();
	});
</script>

<svelte:head>
	<title>{t('adminMembersTitle')} · Angá</title>
	<meta name="description" content={t('adminMembersDescription')} />
</svelte:head>

<div class="admin-root" data-theme="lab">
	<header class="admin-top">
		<div class="admin-brand">
			<BrandMark />
			<span class="wordmark">Angá</span>
			<span class="sep" aria-hidden="true"></span>
			<div>
				<b>{t('adminMembersTitle')}</b>
				<em>
					{store === 'sqlite' ? t('adminStoreDb') : store === 'file' ? t('adminStoreFile') : '—'}
				</em>
			</div>
		</div>
		<div class="top-actions">
			<AuthChip {locale} />
		</div>
	</header>

	<main class="admin-main">
		<div class="intro">
			<a class="back-link" href={resolve('/lab')}>← {t('adminBack')}</a>
			<h1>{t('adminMembersTitle')}</h1>
			<p>{t('adminMembersDescription')}</p>
		</div>

		{#if error}
			<p class="alert" role="alert">{error}</p>
		{/if}
		{#if message}
			<p class="success" role="status">{message}</p>
		{/if}

		{#if mfaRequired}
			<section class="panel mfa-gate" role="status">
				<h2>{t('adminMfaTitle')}</h2>
				<p class="muted">{t('adminMfaDescription')}</p>
				<a
					class="primary"
					href={resolve(`/auth/step-up?returnTo=${encodeURIComponent('/admin/members')}`)}
				>
					{t('adminMfaAction')}
				</a>
			</section>
		{:else}
			<section class="panel" aria-labelledby="member-form-title">
				<h2 id="member-form-title">
					{editing ? t('adminEditMember') : t('adminAddMember')}
				</h2>
				<form class="member-form" onsubmit={saveMember}>
					<div class="field">
						<label for="member-sub">{t('adminSubLabel')}</label>
						<input
							id="member-sub"
							name="sub"
							autocomplete="off"
							spellcheck="false"
							required
							readonly={editing !== null}
							bind:value={sub}
						/>
					</div>
					<div class="field">
						<label for="member-role">{t('adminRoleLabel')}</label>
						<select id="member-role" name="role" bind:value={role}>
							<option value="participant">{t('roleParticipant')}</option>
							<option value="evaluator">{t('roleEvaluator')}</option>
						</select>
					</div>
					{#if role === 'participant'}
						<div class="field">
							<label for="member-agent">{t('adminAgentLabel')}</label>
							<input id="member-agent" name="agentId" autocomplete="off" bind:value={agentId} />
						</div>
						<div class="field wide">
							<label for="member-runs">{t('adminRunsLabel')}</label>
							<textarea id="member-runs" name="runs" rows="2" bind:value={runsText}></textarea>
							<small>{t('adminRunsHint')}</small>
						</div>
					{/if}
					<div class="form-actions">
						{#if editing}
							<button class="ghost" type="button" onclick={resetForm}>
								{t('adminCancelEdit')}
							</button>
						{/if}
						<button class="primary" type="submit" disabled={saving}>
							{saving ? t('adminSaving') : t('adminSaveMember')}
						</button>
					</div>
				</form>
			</section>

			<section class="panel" aria-labelledby="member-list-title">
				<h2 id="member-list-title">{t('membersLink')}</h2>
				{#if loading}
					<p class="muted">{t('adminLoading')}</p>
				{:else if members.length === 0}
					<p class="muted">{t('adminEmpty')}</p>
				{:else}
					<ul class="member-list">
						{#each members as member (member.sub)}
							<li class="member-row">
								<div class="member-info">
									<code>{member.sub}</code>
									{#if member.sub === self}
										<span class="self-chip">{t('adminCurrent')}</span>
									{/if}
									<div class="member-meta">
										<span class={`role-chip ${member.role}`}>
											{member.role === 'evaluator' ? t('roleEvaluator') : t('roleParticipant')}
										</span>
										{#if member.role === 'participant'}
											<span>{member.agentId}</span>
											<span>·</span>
											<span>{(member.runs ?? []).join(', ')}</span>
										{/if}
									</div>
								</div>
								<div class="member-actions">
									<button class="ghost" type="button" onclick={() => startEdit(member)}>
										{t('adminEditMember')}
									</button>
									<button
										class="danger"
										type="button"
										disabled={member.sub === self || removing === member.sub}
										title={member.sub === self ? t('adminSelfLocked') : undefined}
										onclick={() => void removeMember(member)}
									>
										{t('adminRemoveMember')}
									</button>
								</div>
							</li>
						{/each}
					</ul>
				{/if}
			</section>
		{/if}
	</main>
</div>

<style>
	.admin-root {
		min-height: 100dvh;
		background: var(--bg);
		color: var(--text);
		font-family: var(--font-ui);
	}

	.admin-top {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 12px;
		padding: 14px 24px;
		border-bottom: 1px solid var(--border);
		background: var(--top);
		flex-wrap: wrap;
	}

	.admin-brand {
		display: flex;
		align-items: center;
		gap: 10px;
		min-width: 0;
	}

	.wordmark {
		font-family: var(--font-display);
		font-size: 27px;
		letter-spacing: 0.04em;
		text-transform: uppercase;
		line-height: 1;
	}

	.sep {
		width: 1px;
		height: 24px;
		background: var(--border-2);
	}

	.admin-brand b {
		display: block;
		font: 600 13px/1.2 var(--font-ui);
	}

	.admin-brand em {
		display: block;
		font: 500 10.5px/1.2 var(--font-mono);
		font-style: normal;
		color: var(--muted);
		margin-top: 2px;
	}

	.top-actions {
		display: flex;
		align-items: center;
		gap: 8px;
	}

	.admin-main {
		width: min(920px, 100%);
		margin: 0 auto;
		padding: 24px 20px 48px;
		display: flex;
		flex-direction: column;
		gap: 16px;
	}

	.intro h1 {
		margin: 8px 0 4px;
		font: 600 27px/1.1 var(--font-ui);
		letter-spacing: -0.02em;
	}

	.intro p {
		margin: 0;
		color: var(--muted);
		font: 400 13.5px/1.5 var(--font-ui);
	}

	.back-link {
		display: inline-flex;
		align-items: center;
		min-height: 44px;
		color: var(--muted);
		font: 500 12px var(--font-ui);
	}

	.back-link:hover {
		color: var(--text);
	}

	.panel {
		padding: 18px;
		border: 1px solid var(--border);
		border-radius: var(--radius-panel);
		background: var(--panel);
	}

	.panel h2 {
		margin: 0 0 12px;
		font: 600 16px/1.2 var(--font-ui);
	}

	.alert,
	.success {
		margin: 0;
		padding: 10px 12px;
		border-radius: 10px;
		font: 500 12.5px/1.4 var(--font-ui);
	}

	.alert {
		border: 1px solid color-mix(in srgb, var(--accent) 45%, var(--border));
		background: var(--accent-soft);
		color: var(--text);
	}

	.success {
		border: 1px solid var(--ok-border);
		background: var(--ok-bg);
		color: var(--ok);
	}

	.member-form {
		display: grid;
		grid-template-columns: repeat(3, minmax(0, 1fr));
		gap: 12px;
		align-items: end;
	}

	.field {
		display: flex;
		flex-direction: column;
		gap: 5px;
		min-width: 0;
	}

	.field.wide {
		grid-column: 1 / -1;
	}

	.field label {
		font: 600 10.5px/1.2 var(--font-mono);
		letter-spacing: 0.08em;
		text-transform: uppercase;
		color: var(--faint);
	}

	.field input,
	.field select,
	.field textarea {
		min-height: 44px;
		padding: 8px 10px;
		border: 1px solid var(--border-2);
		border-radius: 8px;
		background: var(--bg);
		color: var(--text);
		font: 500 13px/1.3 var(--font-ui);
		width: 100%;
	}

	.field textarea {
		resize: vertical;
	}

	.field small {
		color: var(--muted);
		font: 400 11.5px/1.35 var(--font-ui);
	}

	.form-actions {
		grid-column: 1 / -1;
		display: flex;
		justify-content: flex-end;
		gap: 8px;
		margin-top: 4px;
	}

	button {
		min-height: 44px;
		min-width: 44px;
		padding: 0 14px;
		border-radius: 9px;
		font: 600 12.5px var(--font-ui);
		cursor: pointer;
	}

	.primary {
		border: none;
		background: var(--accent);
		color: var(--accent-ink);
	}

	a.primary {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		align-self: flex-start;
		min-height: 44px;
		padding: 0 14px;
		border-radius: 9px;
		font: 600 12.5px var(--font-ui);
		text-decoration: none;
	}

	.mfa-gate {
		display: flex;
		flex-direction: column;
		gap: 10px;
	}

	.mfa-gate h2 {
		margin: 0;
	}

	.primary:disabled {
		opacity: 0.6;
		cursor: progress;
	}

	.ghost {
		border: 1px solid var(--border-2);
		background: transparent;
		color: var(--text);
	}

	.danger {
		border: 1px solid color-mix(in srgb, var(--accent) 45%, var(--border));
		background: var(--accent-soft);
		color: var(--text);
	}

	.danger:disabled {
		opacity: 0.45;
		cursor: not-allowed;
	}

	.muted {
		margin: 0;
		color: var(--muted);
		font: 500 12.5px var(--font-ui);
	}

	.member-list {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 8px;
	}

	.member-row {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 12px;
		padding: 11px 12px;
		border: 1px solid var(--border);
		border-radius: 10px;
		background: var(--panel-2);
		flex-wrap: wrap;
	}

	.member-info {
		min-width: 0;
		display: flex;
		flex-direction: column;
		gap: 5px;
	}

	.member-info code {
		font: 500 12px/1.3 var(--font-mono);
		overflow-wrap: anywhere;
	}

	.self-chip {
		align-self: flex-start;
		padding: 2px 6px;
		border-radius: 5px;
		border: 1px solid var(--border-2);
		font: 600 9.5px/1.2 var(--font-mono);
		text-transform: uppercase;
		color: var(--muted);
	}

	.member-meta {
		display: flex;
		align-items: center;
		gap: 7px;
		flex-wrap: wrap;
		color: var(--muted);
		font: 500 11.5px/1.3 var(--font-mono);
		overflow-wrap: anywhere;
	}

	.role-chip {
		padding: 2px 6px;
		border-radius: 5px;
		border: 1px solid var(--border-2);
		color: var(--text);
	}

	.role-chip.evaluator {
		background: var(--ok-bg);
		border-color: var(--ok-border);
		color: var(--ok);
	}

	.member-actions {
		display: flex;
		gap: 6px;
		flex-wrap: wrap;
	}

	@media (max-width: 760px) {
		.member-form {
			grid-template-columns: 1fr;
		}

		.admin-top {
			padding: 10px 12px;
		}

		.admin-main {
			padding: 16px 12px 36px;
		}
	}
</style>
