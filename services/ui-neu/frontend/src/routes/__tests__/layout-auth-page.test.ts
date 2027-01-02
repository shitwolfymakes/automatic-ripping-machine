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

vi.mock('$lib/api/auth', () => ({ logout: vi.fn(() => Promise.resolve()) }));

vi.mock('$app/navigation', () => ({ goto: vi.fn(), onNavigate: vi.fn() }));

vi.mock('$lib/stores/auth', async () => {
	const { readable } = await import('svelte/store');
	return {
		initAuth: vi.fn(),
		logoutLocal: vi.fn(),
		role: readable('admin'),
		isAdmin: readable(true),
		isGuest: readable(false)
	};
});

vi.mock('$lib/stores/color-scheme', async () => {
	const { writable } = await import('svelte/store');
	return {
		colorScheme: writable('default'),
		schemeLocksMode: writable(false),
		loadThemesFromApi: vi.fn(),
		// The real theme store loads here (the layout no longer imports it, but the
		// scheme and dashboard stores do) and calls this on every toggle.
		reapplySchemeForCurrentMode: vi.fn()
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
