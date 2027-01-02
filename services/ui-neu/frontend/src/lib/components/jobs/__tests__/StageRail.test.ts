// Open arm the coverage tool reports that is Svelte's, not the component's:
// the screen-reader `{seg.state}` compiles to `(...) ?? ''`, and a segment's
// state is always a string.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/svelte';
import type { writable } from 'svelte/store';
import { EMPTY_LIVE, type JobLive } from '$lib/stores/job-live.svelte';
import type { JobProgressView, ProgressJob } from '$lib/jobs/progress';
import { createRawSnippet } from 'svelte';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const h = vi.hoisted(() => ({ unwatch: vi.fn(), watch: vi.fn(), live: undefined as unknown }));

vi.mock('$lib/stores/job-live.svelte', async (importOriginal) => ({
	...(await importOriginal<typeof import('$lib/stores/job-live.svelte')>()),
	jobLive: { watch: h.watch, get: () => h.live }
}));
vi.mock('$lib/stores/dashboard', async () => {
	const { writable } = await import('svelte/store');
	return { dashboard: writable<unknown>({ review_wait_seconds: 60, ripping_enabled: true }) };
});

import StageRail from '../StageRail.svelte';
import { dashboard } from '$lib/stores/dashboard';

type RailJob = ProgressJob & { id: string };

function job(over: Partial<RailJob> = {}): RailJob {
	return {
		id: 'j1',
		status: 'ripping',
		title: 'Movie',
		rip_progress: { tracks_total: 4, tracks_done: 1, current_track_index: 2 },
		transcode_progress: null,
		wait_start_time: null,
		manual_pause: false,
		episodes_unsure: false,
		metadata_json: null,
		...over
	} as unknown as RailJob;
}

const countdownJob = () =>
	job({ status: 'awaiting_review', rip_progress: null, wait_start_time: new Date().toISOString() });

beforeEach(() => {
	h.unwatch = vi.fn();
	h.watch.mockReset().mockImplementation(() => h.unwatch);
	h.live = {
		...EMPTY_LIVE,
		rip: { pct: 42, etaSeconds: 600 }
	} as unknown as JobLive;
	(dashboard as unknown as ReturnType<typeof writable>).set({ review_wait_seconds: 60, ripping_enabled: true });
});

afterEach(() => {
	cleanup();
	vi.useRealTimers();
	vi.restoreAllMocks();
});

describe('StageRail', () => {
	it('renders five stages in order ID, Wait, Rip, Encode, Done', () => {
		render(StageRail, { job: job() });
		const items = screen.getByRole('list', { name: 'Job stages' }).querySelectorAll('li');
		expect([...items].map((li) => li.textContent?.split(':')[0].trim())).toEqual([
			'ID',
			'Wait',
			'Rip',
			'Encode',
			'Done'
		]);
	});

	it('marks each stage state for a ripping job', () => {
		render(StageRail, { job: job() });
		const items = screen.getByRole('list', { name: 'Job stages' }).querySelectorAll('li');
		expect([...items].map((li) => li.getAttribute('data-state'))).toEqual([
			'done',
			'done',
			'active',
			'pending',
			'pending'
		]);
		expect(items[2].textContent).toContain(': active');
	});

	it('publishes data-stage-rail and data-rail-bar for schemes', () => {
		const { container } = render(StageRail, { job: job() });
		expect(container.querySelector('.stage-rail')).toHaveAttribute('data-stage-rail');
		expect(container.querySelectorAll('[data-rail-bar]')).toHaveLength(5);
	});

	it('shows the readout label, detail and figure', () => {
		const { container } = render(StageRail, { job: job() });
		const readout = container.querySelector('p[data-tone]') as HTMLElement;
		expect(readout.dataset.tone).toBe('default');
		expect(readout.textContent).toContain('Ripping');
		expect(readout.textContent).toContain('title 2 of 4');
		expect(screen.getByText(/42%/)).toBeInTheDocument();
	});

	it('shows a bare label when the readout has no detail or figure', () => {
		const { container } = render(StageRail, { job: job({ status: 'awaiting_user_id', rip_progress: null }) });
		const readout = container.querySelector('p[data-tone]') as HTMLElement;
		expect(readout.textContent?.trim()).toBe('Waiting for identification');
	});

	it('clamps a tiny known percent to a visible sliver', () => {
		h.live = { ...EMPTY_LIVE, rip: { pct: 0, etaSeconds: null } } as unknown as JobLive;
		const { container } = render(StageRail, { job: job() });
		expect((container.querySelector('.stage-rail-fill') as HTMLElement).style.getPropertyValue('--fill-width')).toBe(
			'2%'
		);
	});

	it('shows an unknown-length fill for an active stage without a percent', () => {
		h.live = { ...EMPTY_LIVE, rip: { pct: null, etaSeconds: null } } as unknown as JobLive;
		const { container } = render(StageRail, { job: job() });
		expect(container.querySelector('.stage-rail-fill')?.getAttribute('data-known')).toBe('false');
	});

	it('size md sets data-size', () => {
		const { container } = render(StageRail, { job: job(), size: 'md' });
		expect(container.querySelector('.stage-rail')?.getAttribute('data-size')).toBe('md');
	});

	it('StageRail re-watches when the status changes', async () => {
		const { rerender } = render(StageRail, { job: job() });
		expect(h.watch).toHaveBeenCalledWith({ id: 'j1', status: 'ripping' });
		const first = h.unwatch;
		await rerender({ job: job({ status: 'ripped' }) });
		expect(first).toHaveBeenCalledTimes(1);
		expect(h.watch).toHaveBeenLastCalledWith({ id: 'j1', status: 'ripped' });
		expect(h.watch).toHaveBeenCalledTimes(2);
	});

	it('does not re-watch when only another field changes', async () => {
		const { rerender } = render(StageRail, { job: job() });
		await rerender({ job: job({ title: 'Other' }) });
		expect(h.watch).toHaveBeenCalledTimes(1);
	});

	it('unwatches on unmount', () => {
		const { unmount } = render(StageRail, { job: job() });
		unmount();
		expect(h.unwatch).toHaveBeenCalledTimes(1);
	});

	it('ticks once a second only while counting down', async () => {
		vi.useFakeTimers();
		vi.setSystemTime(new Date('2026-01-01T00:00:00Z'));
		const countdown = job({
			status: 'awaiting_review',
			rip_progress: null,
			wait_start_time: new Date('2026-01-01T00:00:00Z').toISOString()
		});
		const { container } = render(StageRail, { job: countdown });
		const readout = container.querySelector('p[data-tone]') as HTMLElement;
		const before = readout.textContent;
		await vi.advanceTimersByTimeAsync(2000);
		expect(readout.textContent).not.toBe(before);
	});

	it('sets no interval for a job that is not counting down', () => {
		const spy = vi.spyOn(globalThis, 'setInterval');
		render(StageRail, { job: job() });
		expect(spy).not.toHaveBeenCalled();
	});

	it('clears the interval when the countdown ends', () => {
		const spy = vi.spyOn(globalThis, 'clearInterval');
		const { unmount } = render(StageRail, { job: countdownJob() });
		unmount();
		expect(spy).toHaveBeenCalled();
	});

	it('falls back to defaults when the dashboard has not loaded', () => {
		(dashboard as unknown as ReturnType<typeof writable>).set(null);
		const { container } = render(StageRail, { job: countdownJob() });
		expect(container.querySelector('p[data-tone]')?.textContent).toContain('Waiting for review');
	});

	it('holds the countdown while ripping is paused', () => {
		(dashboard as unknown as ReturnType<typeof writable>).set({ review_wait_seconds: 60, ripping_enabled: false });
		const { container } = render(StageRail, { job: countdownJob() });
		expect(container.querySelector('p[data-tone]')?.textContent).toContain('Paused');
	});

	it("the md rail shows each step's detail", () => {
		render(StageRail, { job: job(), size: 'md' });
		const items = [...screen.getByRole('list', { name: 'Job stages' }).querySelectorAll('li')];
		expect(items.map((li) => li.querySelector('.stage-rail-detail')?.textContent)).toEqual([
			'Done',
			'Done',
			'Ripping',
			'Not started',
			'Not started'
		]);
	});

	it('the md rail can leave its readout to the now panel', () => {
		const { container } = render(StageRail, { job: job(), size: 'md', readout: false });
		expect(container.querySelector('.stage-rail-readout')).toBeNull();
	});

	it('the sm rail keeps its readout', () => {
		const { container } = render(StageRail, { job: job() });
		expect(container.querySelector('.stage-rail-readout')).not.toBeNull();
		expect(container.querySelector('.stage-rail-detail')).toBeNull();
	});

	it('hands its view to the content below it', () => {
		const below = createRawSnippet((view: () => JobProgressView) => ({
			render: () => `<p data-testid="below">${view().readout.label}</p>`
		}));
		render(StageRail, { job: job(), size: 'md', readout: false, children: below });
		expect(screen.getByTestId('below')).toHaveTextContent('Ripping');
	});

	it('each md step carries its stage tile colours: the fill it paints while active and the text that reads on it', () => {
		render(StageRail, { job: job(), size: 'md' });
		const items = [...screen.getByRole('list', { name: 'Job stages' }).querySelectorAll('li')];
		expect(items.map((li) => li.style.getPropertyValue('--stage-fill'))).toEqual([
			'var(--color-status-scanning)',
			'var(--color-status-waiting)',
			'var(--color-status-deep-active)',
			'var(--color-status-deep-processing)',
			'var(--color-status-finishing)'
		]);
		expect(items.map((li) => li.style.getPropertyValue('--stage-text'))).toEqual([
			'var(--color-on-status-scanning)',
			'var(--color-on-status-waiting)',
			'var(--color-on-status-ripping)',
			'var(--color-on-status-transcoding)',
			'var(--color-on-status-finishing)'
		]);
	});

	const mdRule = (selector: string) => {
		const css = readFileSync(resolve(__dirname, '../StageRail.svelte'), 'utf8').split('<style>')[1];
		const at = css.indexOf(`${selector} {`);
		expect(at, selector).toBeGreaterThan(-1);
		return css.slice(at).split('}')[0];
	};

	it('an md tile not started yet is the text at 7% under muted text', () => {
		const step = mdRule("[data-size='md'] .stage-rail-step");
		expect(step).toMatch(/--tile-fill: color-mix\(in srgb, var\(--color-text\) 7%, transparent\);/);
		expect(step).toMatch(/--tile-text: var\(--color-text-muted\);/);
	});

	it.each([
		['active', 'var(--stage-fill)', 'var(--stage-text)'],
		['attention', 'var(--color-status-waiting)', 'var(--color-on-status-waiting)'],
		['done', 'var(--color-status-success)', 'var(--color-on-status-success)'],
		['failed', 'var(--color-status-deep-error)', 'var(--color-on-status-error)'],
		['partial', 'var(--color-status-waiting)', 'var(--color-on-status-waiting)']
	])('an md tile in state %s is a solid %s under %s', (state, fill, text) => {
		const r = mdRule(`[data-size='md'] .stage-rail-step[data-state='${state}']`);
		expect(r).toContain(`--tile-fill: ${fill};`);
		expect(r).toContain(`--tile-text: ${text};`);
	});

	it("the rail's status words read each status's text role, never a mix of its fill", () => {
		const rail = mdRule('.stage-rail');
		expect(rail).toContain('--rail-text-waiting: var(--color-status-waiting-text);');
		expect(rail).toContain('--rail-text-success: var(--color-status-success-text);');
		expect(rail).toContain('--rail-text-error: var(--color-status-error-text);');
		expect(rail).not.toMatch(/--rail-text-\w+: color-mix\(in srgb, var\(--color-status-/);
	});

	it('the md tile paints --tile-fill and prints --tile-text, with no ring and no 35% wash', () => {
		const css = readFileSync(resolve(__dirname, '../StageRail.svelte'), 'utf8').split('<style>')[1];
		expect(mdRule("[data-size='md'] .stage-rail-step .stage-rail-bar")).toMatch(/background: var\(--tile-fill\);/);
		expect(mdRule("[data-size='md'] .stage-rail-step :is(.stage-rail-label, .stage-rail-detail)")).toMatch(
			/color: var\(--tile-text\);/
		);
		expect(css).not.toContain('::after');
		expect(css).not.toMatch(/35%/);
		expect(css).not.toMatch(/var\(--color-on-status\)/);
		expect(css).not.toMatch(/var\(--color-on-primary\)/);
	});

	it('the md progress fill is a strip along the tile foot in the tile text, so the label never sits on it', () => {
		const fill = mdRule("[data-size='md'] .stage-rail-fill");
		expect(fill).toMatch(/top: auto;/);
		expect(fill).toMatch(/height: 0\.1875rem;/);
		expect(fill).toMatch(/background: color-mix\(in srgb, var\(--tile-text\) 40%, transparent\);/);
	});
});

describe('StageRail styles', () => {
	it('every step bar carries the shape edge, the 4px ones and the taller current step alike', () => {
		const source = readFileSync(resolve(__dirname, '../StageRail.svelte'), 'utf8');
		const at = source.indexOf('.stage-rail-bar {');
		expect(at).toBeGreaterThan(-1);
		expect(source.slice(at).split('}')[0]).toMatch(/box-shadow: 0 0 0 1px var\(--shape-edge\);/);
	});
});
