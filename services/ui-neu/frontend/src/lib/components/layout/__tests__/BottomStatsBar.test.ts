// Open arms the coverage tool reports that are Svelte's, not the component's:
// the memory used and total and a disk's free space each compile to
// `(...) ?? ''`, and all three are numbers.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { flushSync } from 'svelte';
import type { Writable } from 'svelte/store';
import { renderComponent, screen, cleanup } from '$lib/testing/render';

// Drive the store with a fixed snapshot.
// vi.mock factories are hoisted — all values must be inline (no top-level vars).
vi.mock('$lib/stores/resources.svelte', async () => {
	// Writable so a test can have the storage rows arrive after mount.
	const { writable } = await import('svelte/store');
	return {
		resources: writable({
			cpu_percent: 95,
			cpu_temp: 0,
			memory: { total_gb: 16, used_gb: 8, free_gb: 8, percent: 50 },
			storage: [{ names: ['Raw'], paths: ['/raw'], total_gb: 100, used_gb: 95, free_gb: 5, percent: 95 }]
		}),
		startResources: vi.fn(),
		stopResources: vi.fn()
	};
});

// Writable so a test can navigate between an auth page and a real page.
vi.mock('$app/stores', async () => {
	const { writable } = await import('svelte/store');
	return { page: writable({ url: new URL('http://localhost/'), params: {} }) };
});

import { page } from '$app/stores';
import { resources, startResources, stopResources } from '$lib/stores/resources.svelte';
import BottomStatsBar from '$lib/components/layout/BottomStatsBar.svelte';

function goTo(pathname: string) {
	(page as unknown as Writable<{ url: URL; params: Record<string, string> }>).set({
		url: new URL(`http://localhost${pathname}`),
		params: {}
	});
}

beforeEach(() => {
	goTo('/');
	vi.mocked(startResources).mockClear();
	vi.mocked(stopResources).mockClear();
});

afterEach(() => cleanup());

describe('BottomStatsBar', () => {
	it('fades the storage rows in when they arrive after the first draw', () => {
		const store = resources as unknown as Writable<Record<string, unknown>>;
		let saved: unknown;
		store.update((r) => {
			saved = r.storage;
			return { ...r, storage: [] };
		});
		renderComponent(BottomStatsBar);
		expect(screen.queryByText(/Raw/)).toBeNull();
		store.update((r) => ({ ...r, storage: saved }));
		flushSync();
		expect(screen.getByText(/Raw/)).toBeInTheDocument();
	});

	it('names staging on the row of the disk it shares with raw', () => {
		const store = resources as unknown as Writable<Record<string, unknown>>;
		const row = {
			names: ['RAW_ROOT', 'STAGING_ROOT'],
			paths: ['/raw', '/raw/.staging'],
			total_gb: 100,
			used_gb: 40,
			free_gb: 60,
			percent: 40
		};
		let saved: unknown;
		store.update((r) => {
			saved = r.storage;
			return { ...r, storage: [row] };
		});
		renderComponent(BottomStatsBar);
		expect(screen.getByText('Raw, Staging')).toBeInTheDocument();
		store.update((r) => ({ ...r, storage: saved }));
	});

	it('tones the CPU bar by percent and the disk bar by free space', () => {
		const { container } = renderComponent(BottomStatsBar);
		const fills = container.querySelectorAll('.progress-fill');
		// cpu 95 percent: danger; memory 50: its own accent; 5 GB free: danger
		expect(fills[0]).toHaveAttribute('data-bar', 'danger');
		expect(fills[1]).toHaveAttribute('data-bar', 'mem');
		expect(fills[2]).toHaveAttribute('data-bar', 'danger');
	});

	it('renders CPU, memory and per-root storage', () => {
		renderComponent(BottomStatsBar);
		expect(screen.getByText(/Raw/)).toBeInTheDocument();
		// CPU at 95% present somewhere
		expect(screen.getByText(/95/)).toBeInTheDocument();
		expect(startResources).toHaveBeenCalledTimes(1);
	});

	it('shows one entry per filesystem, named for every folder on it', () => {
		const store = resources as unknown as Writable<Record<string, unknown>>;
		let saved: unknown;
		store.update((r) => {
			saved = r.storage;
			return {
				...r,
				storage: [
					{
						names: ['MEDIA_ROOT', 'LOG_DIR'],
						paths: ['/media', '/logs'],
						total_gb: 100,
						used_gb: 92,
						free_gb: 8,
						percent: 92
					}
				]
			};
		});
		renderComponent(BottomStatsBar);
		expect(screen.getByRole('link', { name: /Media, Logs/ })).toHaveAttribute('href', '/files?root=MEDIA');
		store.update((r) => ({ ...r, storage: saved }));
	});

	it.each(['/login', '/change-password'])('does not render or poll on %s', (path) => {
		goTo(path);
		renderComponent(BottomStatsBar);
		expect(screen.queryByTestId('bottom-stats-bar')).not.toBeInTheDocument();
		expect(startResources).not.toHaveBeenCalled();
	});

	it('starts polling on leaving an auth page and stops on returning to one', () => {
		goTo('/login');
		renderComponent(BottomStatsBar);
		expect(startResources).not.toHaveBeenCalled();

		goTo('/');
		flushSync();
		expect(startResources).toHaveBeenCalledTimes(1);
		expect(screen.getByTestId('bottom-stats-bar')).toBeInTheDocument();

		goTo('/login');
		flushSync();
		expect(stopResources).toHaveBeenCalledTimes(1);
		expect(screen.queryByTestId('bottom-stats-bar')).not.toBeInTheDocument();
	});
});
