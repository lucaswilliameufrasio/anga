<script lang="ts">
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { localeFromUrl, translate, type MessageKey } from '#lib/i18n';
	import BrandMark from '#lib/components/BrandMark.svelte';

	const locale = $derived(localeFromUrl(page.url));
	const t = (key: Parameters<typeof translate>[1]) => translate(locale, key);
	const reason = $derived(page.url.searchParams.get('reason') ?? '');
	const messageKey = $derived<MessageKey>(
		reason === 'not_member'
			? 'deniedNotMember'
			: reason === 'access_denied'
				? 'deniedAccessDenied'
				: reason === 'login_expired'
					? 'deniedLoginExpired'
					: reason === 'invalid_state'
						? 'deniedInvalidState'
						: reason === 'invalid_request'
							? 'deniedInvalidRequest'
							: reason === 'verification_failed'
								? 'deniedVerificationFailed'
								: reason === 'idp_unavailable'
									? 'deniedIdpUnavailable'
									: reason === 'idp_error'
										? 'deniedIdpError'
										: reason === 'mfa_required'
											? 'deniedMfaRequired'
											: 'deniedDefault'
	);
	const signInHref = $derived(
		resolve(`/auth/login?returnTo=${encodeURIComponent(locale === 'en' ? '/?lang=en' : '/')}`)
	);

	$effect(() => {
		document.documentElement.lang = locale === 'en' ? 'en' : 'pt-BR';
	});
</script>

<svelte:head>
	<title>{t('appTitleJandaia')}</title>
	<meta name="description" content={t('authPageLabel')} />
</svelte:head>

<main class="auth-page" data-theme="jandaia">
	<section class="auth-card glass" role="alert" aria-labelledby="auth-title">
		<div class="auth-brand">
			<BrandMark />
			<span class="auth-wordmark">Angá</span>
		</div>
		<p class="eyebrow">{t('authPageLabel')}</p>
		<h1 id="auth-title">{t('deniedTitle')}</h1>
		<p class="auth-body">{t(messageKey)}</p>
		<a class="auth-cta" href={signInHref}>{t('signInAgain')}</a>
	</section>
</main>

<style>
	.auth-page {
		min-height: 100dvh;
		display: grid;
		place-items: center;
		padding: 24px 16px;
		font-family: var(--font-ui);
		color: var(--text);
		background:
			radial-gradient(circle at 20% 15%, rgba(14, 110, 119, 0.5), transparent 45%),
			radial-gradient(circle at 82% 80%, rgba(255, 122, 89, 0.16), transparent 42%), #081018;
	}

	.auth-card {
		width: min(460px, 100%);
		padding: 32px;
		border-radius: var(--radius-panel);
		display: flex;
		flex-direction: column;
		gap: 14px;
	}

	.auth-brand {
		display: flex;
		align-items: center;
		gap: 10px;
		margin-bottom: 6px;
	}

	.auth-wordmark {
		font-family: var(--font-display);
		font-size: 27px;
		letter-spacing: 0.04em;
		text-transform: uppercase;
		color: var(--text);
		padding-top: 3px;
	}

	h1 {
		margin: 0;
		font: 600 24px/1.2 var(--font-ui);
		letter-spacing: -0.015em;
		color: var(--text);
	}

	.auth-body {
		margin: 0;
		font: 400 14px/1.55 var(--font-ui);
		color: var(--muted);
	}

	.auth-cta {
		margin-top: 10px;
		min-height: 44px;
		padding: 0 18px;
		border-radius: 12px;
		display: inline-flex;
		align-items: center;
		justify-content: center;
		background: var(--accent);
		color: var(--accent-ink);
		font: 600 13.5px var(--font-ui);
		transition: filter var(--motion-fast) ease;
	}

	.auth-cta:hover {
		filter: brightness(1.08);
	}
</style>
