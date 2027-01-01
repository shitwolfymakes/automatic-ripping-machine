// The episode panel follows the job's rip feed: the row of the title being ripped shows the percent the job
// page's rip bar draws, and it goes when the title stops ripping.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, cleanup, within } from '$lib/testing/render';

vi.mock('$lib/stores/auth', async () => {
	const { derived, writable } = await import('svelte/store');
	const _role = writable<string | null>('admin');
	return { role: { subscribe: _role.subscribe }, isAdmin: derived(_role, (r) => r === 'admin') };
});
const fetchIdentity = vi.fn();
vi.mock('$lib/api/identity', () => ({
	fetchIdentity: (...a: unknown[]) => fetchIdentity(...a),
	matchIdentity: vi.fn(),
	unpinIdentity: vi.fn(),
	clearEpisodeMatch: vi.fn(),
	fetchEpisodes: vi.fn(() =>
		Promise.resolve({ source_id: 'placement:episode_runtime:tmdb', show_id: '5084', season: 1, episodes: [] })
	),
	fetchSeasons: vi.fn(() =>
		Promise.resolve({ source_id: 'placement:episode_runtime:tmdb', show_id: '5084', seasons: [1] })
	)
}));
vi.mock('$lib/api/config', () => ({
	fetchConfigView: vi.fn(() =>
		Promise.resolve({ provider_settings: {}, episode_sources: ['tmdb'], episode_match_tolerance_seconds: 300 })
	)
}));
vi.mock('$lib/api/jobs', () => ({
	fetchNamingPreview: vi.fn(() =>
		Promise.resolve({ routed: true, job_output_dir: '', job_output_name: '', items: [] })
	),
	updateTrack: vi.fn()
}));
vi.mock('$lib/api/ws', () => ({
	wsClient: { subscribe: vi.fn(() => vi.fn()), start: vi.fn(), stop: vi.fn() }
}));

import EpisodeMatchPanel from '../EpisodeMatchPanel.svelte';
import { wsClient } from '$lib/api/ws';
import { createJob, createTrack } from '$lib/__fixtures__/job';
import type { IdentityView, JobView, TrackStatus, TrackView } from '$lib/types/api.gen';

const TMDB = 'placement:episode_runtime:tmdb';
const identity: IdentityView = {
	sources: { [TMDB]: { status: 'ok' } },
	pin: {},
	tracks: [0, 1].map((i) => ({
		track_id: `trk_${i}`,
		source_ref: `t0${i}`,
		role: 'episode',
		season: 1,
		episode_number: i + 1,
		episode_name: `Ep ${i + 1}`,
		identity_provenance: { episode_number: TMDB },
		proposals: {}
	}))
};

// Each test uses its own job and track ids: the live store is shared and keeps samples by track.
let n = 0;
let JOB = '';
let ids: [string, string] = ['', ''];
beforeEach(() => {
	n += 1;
	JOB = `job_rip_${n}`;
	ids = [`trk_${n}_a`, `trk_${n}_b`];
	vi.mocked(wsClient.subscribe).mockClear();
	fetchIdentity.mockResolvedValue({
		...identity,
		tracks: identity.tracks!.map((t, i) => ({ ...t, track_id: ids[i] }))
	});
});
afterEach(cleanup);

const job = (o: Partial<JobView> = {}) =>
	createJob({ id: JOB, status: 'ripping', rip_invocation: 'per_title', media_type: 'tv', has_series: true, ...o });
const tracks = (first: TrackStatus, attempts = 1): TrackView[] => [
	createTrack({
		id: ids[0],
		job_id: JOB,
		source_ref: 't00',
		index: 0,
		status: first,
		attempts,
		duration_seconds: 3000
	}),
	createTrack({ id: ids[1], job_id: JOB, source_ref: 't01', index: 1, status: 'queued', duration_seconds: 3000 })
];

function emitRip(payload: Record<string, unknown>) {
	const call = vi.mocked(wsClient.subscribe).mock.calls.find(([topic]) => topic === `ripper.progress.${JOB}`);
	(call?.[1] as (env: { payload: Record<string, unknown> }) => void)({ payload });
}
const trackFrame = (pct: number, attempts = 1) => ({
	progress_pct: 5,
	track_id: ids[0],
	track_pct: pct,
	track_attempts: attempts
});
const matchCell = async (ref: string) => {
	const tr = (await screen.findByText(ref, { selector: 'td' })).closest('tr')!;
	return within(tr).getAllByRole('cell')[2];
};

describe('EpisodeMatchPanel live rip percent', () => {
	it('follows the rip feed and shows the percent on the row being ripped, updating per report', async () => {
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks: tracks('in_progress') } });
		expect(await within(await matchCell('t00')).findByText('ripping')).toBeInTheDocument();
		expect(vi.mocked(wsClient.subscribe).mock.calls.map(([t]) => t)).toContain(`ripper.progress.${JOB}`);

		emitRip(trackFrame(42));
		expect(await within(await matchCell('t00')).findByText('ripping 42%')).toBeInTheDocument();
		emitRip(trackFrame(57));
		expect(await within(await matchCell('t00')).findByText('ripping 57%')).toBeInTheDocument();
		expect(within(await matchCell('t01')).queryByText(/ripping/)).toBeNull();
	});

	it('never moves the percent back within an attempt', async () => {
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks: tracks('in_progress') } });
		await matchCell('t00');
		emitRip(trackFrame(60));
		await within(await matchCell('t00')).findByText('ripping 60%');
		// The job page's rip bar records the high-water it draws; the row reads it.
		const { jobLive } = await import('$lib/stores/job-live.svelte');
		jobLive.noteRipPct(JOB, ids[0], 1, 60);
		emitRip(trackFrame(40));
		await new Promise((r) => setTimeout(r, 0));
		expect(within(await matchCell('t00')).getByText('ripping 60%')).toBeInTheDocument();
	});

	it('ignores a report from an earlier attempt', async () => {
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks: tracks('in_progress', 2) } });
		await matchCell('t00');
		emitRip(trackFrame(80, 1));
		await new Promise((r) => setTimeout(r, 0));
		expect(within(await matchCell('t00')).getByText('ripping')).toBeInTheDocument();
	});

	it('uses the job-level figure naming the track for a rip that sends no per-track figures', async () => {
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks: tracks('in_progress') } });
		await matchCell('t00');
		emitRip({ progress_pct: 30, track_id: ids[0] });
		expect(await within(await matchCell('t00')).findByText('ripping 30%')).toBeInTheDocument();
	});

	it('clears the percent when the title leaves in_progress', async () => {
		const { rerender } = renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks: tracks('in_progress') } });
		await matchCell('t00');
		emitRip(trackFrame(42));
		await within(await matchCell('t00')).findByText('ripping 42%');
		await rerender({ job: job(), tracks: tracks('done') });
		expect(within(await matchCell('t00')).queryByText(/ripping/)).toBeNull();
		await rerender({ job: job({ status: 'ripped' }), tracks: tracks('failed') });
		expect(within(await matchCell('t00')).getByText('rip failed')).toBeInTheDocument();
	});

	it('does not follow the rip feed of a job that is not ripping', async () => {
		renderComponent(EpisodeMatchPanel, {
			props: { job: job({ status: 'awaiting_review', rip_invocation: null }), tracks: tracks('queued') }
		});
		await matchCell('t00');
		expect(vi.mocked(wsClient.subscribe).mock.calls.map(([t]) => t)).not.toContain(`ripper.progress.${JOB}`);
	});
});
