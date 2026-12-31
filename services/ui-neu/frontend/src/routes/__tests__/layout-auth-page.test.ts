import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import Layout from '../+layout.svelte';
import { createRawSnippet } from 'svelte';

vi.mock('$app/stores', async () => {
	const { readable } = await import('svelte/store');
	return { page: readable({ url: { pathname: '/login' }, params: {} }) };
});

vi.mock('$lib/api/client', () => ({
	setUnauthorizedHandler: vi.fn(),
	getToken: () => 'admin-token'
}));

// These tests exercise the 401/session-expiry path. Tokenless browsing is a
// valid state — a 401 just routes straight to /login, no guest attempt.
const apiLogoutMock = vi.fn(() => Promise.resolve());
vi.mock('$lib/api/auth', () => ({
	logout: () => apiLogoutMock()
}));

const gotoMock = vi.fn();
vi.mock('$app/navigation', () => ({
	goto: (...args: unknown[]) => gotoMock(...args),
	onNavigate: vi.fn()
}));

const logoutLocalMock = vi.fn();
vi.mock('$lib/stores/auth', async () => {
	const { derived, writable } = await import('svelte/store');
	// Mirrors the real store's split: isAdmin reads the persisted role, but
	// isGuest is simply "no token" — NOT role === 'guest'. A guest never logs
	// in, so its role is null; a role-based isGuest would report false for an
	// anonymous visitor and show them admin chrome.
	const _role = writable<string | null>('admin');
	const _isAuthenticated = writable<boolean>(true);
	return {
		initAuth: vi.fn(),
		logoutLocal: () => logoutLocalMock(),
		role: { subscribe: _role.subscribe },
		isAdmin: derived(_role, (r) => r === 'admin'),
		isGuest: derived(_isAuthenticated, (a) => !a),
		// Test-only helper — sets both halves the way a real session would, so a
		// test can't leave the two in a combination production never produces.
		__setSession: (kind: 'admin' | 'guest') => {
			_role.set(kind === 'admin' ? 'admin' : null);
			_isAuthenticated.set(kind === 'admin');
		}
	};
});

vi.mock('$lib/stores/theme', async () => {
	const { writable } = await import('svelte/store');
	return { theme: writable('dark'), toggleTheme: vi.fn() };
});

vi.mock('$lib/stores/color-scheme', async () => {
	const { writable } = await import('svelte/store');
	return {
		colorScheme: writable('default'),
		schemeLocksMode: writable(false),
		loadThemesFromApi: vi.fn()
	};
});

vi.mock('$lib/stores/dashboard', async () => {
	const { writable } = await import('svelte/store');
	const store = writable({
		db_available: true,
		arm_online: true,
		active_jobs: [],
		drives_online: 0,
		drives: {},
		notification_count: 0,
		ripping_enabled: true,
		transcoder_online: false,
		transcoder_stats: null,
		active_transcodes: []
	});
	return {
		dashboard: {
			...store,
			start: vi.fn(),
			stop: vi.fn(),
			error: writable(null)
		}
	};
});

vi.mock('$lib/api/config', async (importOriginal) => ({
	...(await importOriginal<typeof import('$lib/api/config')>()),
	setRippingEnabled: vi.fn(() => Promise.resolve())
}));

// The auth and setup pages render outside the app shell. The wrapper they get
// must not carry the theme name as a class: tokens.css's `.dark { }` block
// re-declares every mode-flipped role on any element with that class, which
// would override the scheme's inline tokens on <html> for the whole page.
describe('layout on an auth page', () => {
	afterEach(cleanup);

	it('renders the page without a theme-class wrapper', () => {
		const { container } = renderComponent(Layout, {
			props: {
				children: createRawSnippet(() => ({ render: () => '<p>Sign in to ARM</p>' }))
			}
		});
		expect(screen.getByText('Sign in to ARM')).toBeInTheDocument();
		expect(container.querySelector('.dark, .light')).toBeNull();
		expect(container.querySelector('[data-sidebar]')).toBeNull();
	});
});
