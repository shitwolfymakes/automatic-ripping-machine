import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
// Open arms the coverage tool reports, none of which can run. Four are
// Svelte's: the memory used and total and a disk's free space are numbers, and
// the CPU temperature text is a string, each interpolated through a compiled
// `(...) ?? ''`. One is the component's own: `($resources.cpu_temp ?? 0)` in
// the temperature text sits inside `{#if ($resources.cpu_temp ?? 0) > 0}`, so
// cpu_temp is always set where it is read.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderComponent, screen, waitFor, cleanup } from '$lib/testing/render';
import { flushSync } from 'svelte';

const h = vi.hoisted(() => ({ store: null as unknown as Record<string, unknown> }));
vi.mock('$lib/stores/resources.svelte', async () => {
	const { writable } = await import('svelte/store');
	const snapshot = writable({
		cpu_percent: 12,
		cpu_temp: null as number | null,
		memory: { total_gb: 16, used_gb: 4, free_gb: 12, percent: 25 },
		storage: [] as {
			names: string[];
			paths: string[];
			total_gb: number;
			used_gb: number;
			free_gb: number;
			percent: number;
		}[]
	});
	const initialized = writable(false);
	h.store = { snapshot, initialized };
	return { resources: Object.assign(snapshot, { initialized }) };
});

let respond: () => Promise<unknown> = () => Promise.resolve({ version: '0' });
let calls = 0;
vi.mock('$lib/api/system', () => ({
	fetchSystemVersion: () => {
		calls += 1;
		return respond();
	}
}));

import SidebarStats from '../SidebarStats.svelte';
import { VERSION_CHIP_TIMEOUT_MS } from '$lib/layout/version-chip';
import type { Writable } from 'svelte/store';

const initialized = () => h.store.initialized as Writable<boolean>;
const snapshot = () => h.store.snapshot as Writable<Record<string, unknown>>;

describe('SidebarStats', () => {
	beforeEach(() => {
		calls = 0;
	});
	afterEach(() => {
		cleanup();
		initialized().set(false);
	});

	it('draws nothing until the first resources poll lands', async () => {
		respond = () => Promise.resolve({ version: '1' });
		const { container } = renderComponent(SidebarStats);
		flushSync();
		expect(container.querySelector('[data-sidebar-stats]')).toBeNull();
		// The chip mounts with the panel, so nothing asks for the version yet.
		expect(calls).toBe(0);
		initialized().set(true);
		flushSync();
		expect(container.querySelector('[data-sidebar-stats]')).not.toBeNull();
		expect(screen.getByText('12%')).toBeInTheDocument();
		await waitFor(() => expect(calls).toBe(1));
	});

	it('keeps the panel hidden until the version chip settles, so the chip cannot push the bars up', async () => {
		let release: (v: unknown) => void = () => {};
		respond = () => new Promise((resolve) => (release = resolve));
		initialized().set(true);
		const { container } = renderComponent(SidebarStats);
		const panel = () => container.querySelector('[data-sidebar-stats]') as HTMLElement;
		expect(panel().hasAttribute('data-pending')).toBe(true);
		await waitFor(() => expect(calls).toBe(1));
		release({ version: '1' });
		expect(await screen.findByText('v1')).toBeInTheDocument();
		expect(panel().hasAttribute('data-pending')).toBe(false);
		expect(panel().querySelector('[data-version-chip]')).not.toBeNull();
	});

	it('shows the bars without a chip once a version read that never answers times out', async () => {
		vi.useFakeTimers();
		respond = () => new Promise(() => {});
		initialized().set(true);
		const { container } = renderComponent(SidebarStats);
		const panel = () => container.querySelector('[data-sidebar-stats]') as HTMLElement;
		expect(panel().hasAttribute('data-pending')).toBe(true);
		await vi.advanceTimersByTimeAsync(VERSION_CHIP_TIMEOUT_MS);
		expect(panel().hasAttribute('data-pending')).toBe(false);
		expect(panel().querySelector('[data-version-chip]')).toBeNull();
		vi.useRealTimers();
	});

	it('shows the CPU temperature and the storage rows once ready', async () => {
		respond = () => Promise.resolve({ version: '1' });
		snapshot().update((s) => ({
			...s,
			cpu_temp: 61,
			storage: [{ names: ['Raw'], paths: ['/raw'], total_gb: 100, used_gb: 40, free_gb: 60, percent: 40 }]
		}));
		initialized().set(true);
		renderComponent(SidebarStats);
		expect(await screen.findByText('60 GB free')).toBeInTheDocument();
		expect(screen.getByText(/61/)).toBeInTheDocument();
		expect(screen.getByText('Raw')).toBeInTheDocument();
	});

	it('tones a disk bar by its free space, not its percent: 60 GB free on a 40 percent disk warns', async () => {
		snapshot().update((s) => ({
			...s,
			storage: [{ names: ['Raw'], paths: ['/raw'], total_gb: 100, used_gb: 40, free_gb: 60, percent: 40 }]
		}));
		initialized().set(true);
		const { container } = renderComponent(SidebarStats);
		await screen.findByText('60 GB free');
		const fills = container.querySelectorAll('.progress-fill');
		// cpu 12 percent and memory 25 keep their own accents
		expect(fills[0]).toHaveAttribute('data-bar', 'cpu');
		expect(fills[1]).toHaveAttribute('data-bar', 'mem');
		expect(fills[2]).toHaveAttribute('data-bar', 'warning');
	});

	it('shows one row per filesystem, named for every folder on it', async () => {
		snapshot().update((s) => ({
			...s,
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
		}));
		initialized().set(true);
		renderComponent(SidebarStats);
		const row = await screen.findByRole('link', { name: /Media, Logs/ });
		expect(row).toHaveAttribute('href', '/files?root=MEDIA');
	});

	it.each([
		[50, null],
		[69.6, 'warm'],
		[72, 'warm'],
		[90, 'hot']
	])('marks the CPU temperature %s as %s', async (temp, heat) => {
		respond = () => Promise.resolve({ version: '1' });
		snapshot().update((v) => ({ ...v, cpu_temp: temp }));
		initialized().set(true);
		const { container } = renderComponent(SidebarStats);
		expect(await screen.findByText('v1')).toBeInTheDocument();
		const el = container.querySelector('.stats-bar-side-temp') as HTMLElement;
		expect(el.hasAttribute('data-cpu-temp')).toBe(true);
		expect(el.textContent).toContain(`${Math.round(temp)}`);
		if (heat === null) expect(el.hasAttribute('data-heat')).toBe(false);
		else expect(el.getAttribute('data-heat')).toBe(heat);
	});

	it('colours the temperature from text roles only', () => {
		const source = readFileSync(resolve(__dirname, '../SidebarStats.svelte'), 'utf8');
		const start = source.indexOf('.stats-bar-side-temp {');
		expect(source.slice(start, source.indexOf('}', start))).toContain('color: var(--color-text-muted)');
		expect(source).toContain(".stats-bar-side-temp[data-heat='warm']");
		expect(source).toContain('color: var(--color-warning-text)');
		expect(source).toContain(".stats-bar-side-temp[data-heat='hot']");
		expect(source).toContain('color: var(--color-danger-text)');
		expect(source).not.toContain('--color-accent');
	});
});
