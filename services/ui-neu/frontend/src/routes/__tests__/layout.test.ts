import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import Layout from '../+layout.svelte';
import { createRawSnippet } from 'svelte';

vi.mock('$app/stores', async () => {
	const { readable } = await import('svelte/store');
	return { page: readable({ url: { pathname: '/' }, params: {} }) };
});

// Capture the unauthorized handler the layout registers, so the test can fire
// a simulated session-expiry 401 and assert the layout's response.
let capturedOn401: (() => void) | null = null;
const getTokenMock = vi.fn(() => 'admin-token' as string | null);
vi.mock('$lib/api/client', () => ({
	setUnauthorizedHandler: (fn: () => void) => {
		capturedOn401 = fn;
	},
	getToken: () => getTokenMock()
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

function childSnippet() {
	return createRawSnippet(() => ({
		render: () => '<p>Page Content</p>'
	}));
}

describe('Layout', () => {
	afterEach(() => {
		cleanup();
		capturedOn401 = null;
		gotoMock.mockClear();
		logoutLocalMock.mockClear();
		getTokenMock.mockReset();
		getTokenMock.mockReturnValue('admin-token');
		apiLogoutMock.mockClear();
		apiLogoutMock.mockResolvedValue(undefined);
	});

	describe('session expiry (401 handler)', () => {
		it('stops dashboard polling when the session goes stale', async () => {
			const { dashboard } = await import('$lib/stores/dashboard');
			renderComponent(Layout, { props: { children: childSnippet() } });
			expect(capturedOn401).toBeTypeOf('function');
			(dashboard.stop as ReturnType<typeof vi.fn>).mockClear();

			// Simulate a poll request 401ing after the session expired.
			capturedOn401!();
			await vi.waitFor(() => expect(gotoMock).toHaveBeenCalledWith('/login'));

			// The poll loop MUST be stopped so it can't keep 401-storming.
			expect(dashboard.stop).toHaveBeenCalled();
			expect(logoutLocalMock).toHaveBeenCalled();
		});

		it('does not re-navigate on repeated 401s once already on /login', async () => {
			renderComponent(Layout, { props: { children: childSnippet() } });
			// First 401 routes straight to /login.
			capturedOn401!();
			await vi.waitFor(() => expect(gotoMock).toHaveBeenCalledTimes(1));
			gotoMock.mockClear();

			// The dashboard's allSettled fan-out fires on401 once per failed
			// request (6 endpoints) per tick. Subsequent fires must NOT pile up
			// redundant goto('/login') calls (which deselect login inputs).
			capturedOn401!();
			capturedOn401!();
			await Promise.resolve();
			expect(gotoMock).not.toHaveBeenCalled();
		});
	});

	it('hides the resource stats surfaces when the Interface preference is off', async () => {
		const { setUiPref } = await import('$lib/stores/ui-prefs');
		setUiPref('showStats', true);
		const { unmount } = renderComponent(Layout, { props: { children: childSnippet() } });
		expect(document.querySelector('[data-testid="bottom-stats-bar"]')).not.toBeNull();
		unmount();
		setUiPref('showStats', false);
		renderComponent(Layout, { props: { children: childSnippet() } });
		expect(document.querySelector('[data-testid="bottom-stats-bar"]')).toBeNull();
		setUiPref('showStats', true);
	});

	it('renders navigation links for v3-supported screens', () => {
		renderComponent(Layout, { props: { children: childSnippet() } });
		expect(screen.getByText('Dashboard')).toBeInTheDocument();
		expect(screen.getByText('Notifications')).toBeInTheDocument();
		expect(screen.getByText('Settings')).toBeInTheDocument();
	});

	it('shows the Help nav item linking to /help', () => {
		renderComponent(Layout, { props: { children: childSnippet() } });
		expect(screen.getByText('Help').closest('a')?.getAttribute('href')).toBe('/help');
	});

	it('shows Files nav item (file browser is enabled in v3)', () => {
		renderComponent(Layout, { props: { children: childSnippet() } });
		expect(screen.getByText('Files')).toBeInTheDocument();
	});

	it('shows the Logs nav item (job-scoped log browser is enabled)', () => {
		renderComponent(Layout, { props: { children: childSnippet() } });
		expect(screen.getByText('Logs')).toBeInTheDocument();
	});

	it('renders children content', () => {
		renderComponent(Layout, { props: { children: childSnippet() } });
		expect(screen.getByText('Page Content')).toBeInTheDocument();
	});

	it('renders ARM logo', () => {
		renderComponent(Layout, { props: { children: childSnippet() } });
		const logos = screen.getAllByAltText('ARM');
		expect(logos.length).toBeGreaterThanOrEqual(1);
	});

	it('topnav ripping count excludes transcoding jobs', async () => {
		const { dashboard } = await import('$lib/stores/dashboard');

		// Set active_jobs with one ripping and one transcoding job
		dashboard.update(() => ({
			db_available: true,
			arm_online: true,
			active_jobs: [
				{ job_id: 1, status: 'ripping', title: 'Movie A' },
				{ job_id: 2, status: 'transcoding', title: 'Movie B' }
			] as never[],
			drives_online: 1,
			drives: {},
			preparing: [],
			notification_count: 0,
			ripping_enabled: true,
			hold_for_review: false,
			makemkv_key_valid: null,
			makemkv_key_checked_at: null,
			transcoder_online: false,
			transcoder_stats: null,
			active_transcodes: [],
			review_wait_seconds: 60
		}));

		renderComponent(Layout, { props: { children: childSnippet() } });

		// Should show "1 ripping", not "2 ripping"
		const rippingBadges = screen.getAllByText(/ripping/i);
		const rippingBadge = rippingBadges.find((el) => el.textContent?.match(/^\d+ ripping$/));
		expect(rippingBadge?.textContent).toBe('1 ripping');
	});
});

describe('the scrolling main area', () => {
	it('anchors the hidden labels of its pages, so one low on a page cannot stretch the document', async () => {
		const { readFileSync } = await import('node:fs');
		const source = readFileSync('src/routes/+layout.svelte', 'utf8');
		expect(source).toMatch(/<main[^>]*class="[^"]*\brelative\b[^"]*\boverflow-y-auto\b/);
	});
});
