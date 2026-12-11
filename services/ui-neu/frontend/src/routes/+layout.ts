import { redirect } from '@sveltejs/kit';
import type { LayoutLoad } from './$types';
import { hydrateConfig, hydrateMetadataProviders } from '$lib/stores/config';
import { getToken } from '$lib/api/client';
import { persistedRole } from '$lib/stores/auth';
import { probeFirstRun, probeGuestAccess } from '$lib/api/probes';

export const prerender = false;
export const ssr = false;

// Once setup is confirmed complete, stop checking on every navigation.
// Only a hard page refresh (F5) resets this, which is the correct behavior
// since completing setup or clearing the DB are deliberate actions.
let setupConfirmedComplete = false;

// Hydrate feature flags once per page load.
let configHydrated = false;
// The metadata provider list loads once it succeeds: a failed load (the backend
// restarting) is asked for again on the next navigation.
let providersLoaded = false;

// Anonymous (tokenless) requests act as the guest backend-side. With guest
// access off every one of them 401s, so the shell must not mount and start its
// pollers just to be bounced to /login. Once an anonymous probe lets the
// visitor in, it is not repeated for this page load.
let anonymousVisitAllowedCached = false;

// False only when the backend says an anonymous visitor is not allowed in. An
// unreachable or erroring backend counts as allowed, like the setup check below:
// the normal UI shows the outage, and should guest access turn out to be off
// once the backend is back, the shell's 401 handler routes to /login. Raw
// fetch, not the API client, whose 401 handler must not fire for a probe.
async function anonymousVisitAllowed(fetchFn: typeof fetch): Promise<boolean> {
	if (anonymousVisitAllowedCached || getToken() !== null) return true;
	if ((await probeGuestAccess(fetchFn)) === 'closed') return false;
	anonymousVisitAllowedCached = true;
	return true;
}

function isAdminSession(): boolean {
	try {
		return getToken() !== null && persistedRole() === 'admin';
	} catch {
		return false;
	}
}

// The sign-in pages need neither the config nor a session.
function isSignInPage(url: URL): boolean {
	return url.pathname.startsWith('/login') || url.pathname.startsWith('/change-password');
}

async function hydrateConfigFirstTime(): Promise<void> {
	if (configHydrated) return;
	await hydrateConfig();
	configHydrated = true;
}

async function loadProvidersUntilLoaded(): Promise<void> {
	if (providersLoaded) return;
	providersLoaded = await hydrateMetadataProviders();
}

// The config (once per page load) and the metadata provider list (provider
// names, id keys and capabilities; until it has loaded) the pages read.
async function hydrateConfigOnce(): Promise<void> {
	await Promise.all([hydrateConfigFirstTime(), loadProvidersUntilLoaded()]);
}

function skipsSetupCheck(url: URL): boolean {
	// The walkthrough itself.
	if (url.pathname.startsWith('/setup')) return true;

	// Skip if we already know setup is done (cached from a previous navigation)
	if (setupConfirmedComplete) return true;

	// Only the admin runs setup; guests browse normally. "Finish later" is
	// server-wide: the status endpoint then reports first_run=false.
	return !isAdminSession();
}

export const load: LayoutLoad = async ({ url, fetch }) => {
	if (isSignInPage(url)) return {};

	if (!(await anonymousVisitAllowed(fetch))) redirect(307, '/login');

	if (skipsSetupCheck(url)) {
		await hydrateConfigOnce();
		return {};
	}

	// The shell cannot draw until load returns, so the config and the
	// first-run probe go out together rather than one after the other.
	// null = ARM unreachable or erroring (503, etc.): don't redirect, let the
	// normal UI handle it.
	const [, firstRun] = await Promise.all([hydrateConfigOnce(), probeFirstRun(fetch)]);
	if (firstRun === true) redirect(307, '/setup');
	// Setup is complete or deferred - cache this so we don't re-check on every click
	if (firstRun === false) setupConfirmedComplete = true;

	return {};
};
