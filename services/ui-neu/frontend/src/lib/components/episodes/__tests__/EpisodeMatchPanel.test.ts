// The statement left uncovered at `bind:form={rerun}` in EpisodeMatchPanel.svelte is the setter Svelte compiles
// for the binding; it cannot run, since RerunPanel sets the form's fields and never replaces the form.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { EXTRA_ROLES } from '$lib/jobs/track-roles';
import { renderComponent, screen, cleanup, fireEvent, waitFor, within } from '$lib/testing/render';

vi.mock('$lib/stores/auth', async () => {
	const { derived, writable } = await import('svelte/store');
	const _role = writable<string | null>('admin');
	return {
		role: { subscribe: _role.subscribe },
		isAdmin: derived(_role, (r) => r === 'admin'),
		// Test-only helper — not part of the real module's public API.
		__setRole: (r: string | null) => _role.set(r)
	};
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
		Promise.resolve({ source_id: 'placement:episode_runtime:tmdb', show_id: '5084', seasons: [1, 2, 3] })
	)
}));
vi.mock('$lib/api/config', () => ({
	fetchConfigView: vi.fn(() =>
		Promise.resolve({
			provider_settings: { thediscdb: { enabled: true } },
			episode_auto_apply: true,
			episode_sources: ['thediscdb', 'tmdb', 'tvmaze', 'tvdb'],
			episode_match_tolerance_seconds: 300
		})
	)
}));
vi.mock('$lib/api/jobs', () => ({
	fetchNamingPreview: vi.fn(() =>
		Promise.resolve({ routed: true, job_output_dir: '', job_output_name: '', items: [] })
	),
	updateTrack: vi.fn(),
	patchJob: vi.fn(() => Promise.resolve({}))
}));

import EpisodeMatchPanel from '../EpisodeMatchPanel.svelte';
import { fetchNamingPreview, patchJob, updateTrack } from '$lib/api/jobs';
import { clearEpisodeMatch, fetchEpisodes, fetchSeasons, matchIdentity, unpinIdentity } from '$lib/api/identity';
import type { IdentityView, JobView, MatchPreview, TrackView } from '$lib/types/api.gen';
import { previewOver } from '$lib/__fixtures__/match-preview';

const LENGTHS = [3093, 3033, 3092, 3070, 3078, 542];
const tracks = LENGTHS.map((d, i) => ({ id: `trk_${i}`, source_ref: `t0${i}`, duration_seconds: d }) as TrackView);
const job = (o: Partial<JobView> = {}) => ({ id: 'job_1', has_series: true, media_type: 'tv', ...o }) as JobView;
const applied: IdentityView = {
	sources: {
		'placement:episode_runtime:tmdb': { status: 'ok' },
		'placement:episode_runtime:tvmaze': { status: 'ok', detail: 'matched 5 of 6' }
	},
	pin: {},
	tracks: LENGTHS.map((_, i) => ({
		track_id: `trk_${i}`,
		source_ref: `t0${i}`,
		role: i === 5 ? 'extra' : 'episode',
		season: 1,
		episode_number: i === 5 ? null : i + 1,
		episode_name: i === 5 ? null : `Ep ${i + 1}`,
		identity_provenance: (i === 5 ? {} : { episode_number: 'placement:episode_runtime:tmdb' }) as Record<
			string,
			string
		>,
		proposals: { 'placement:episode_runtime:tmdb': { episode: i + 1, confidence: 0.9 } }
	}))
};

// Nothing placed and no saved season: the row seasons fall back to the job's.
const unplaced: IdentityView = {
	...applied,
	tracks: applied.tracks!.map((t) => ({
		...t,
		role: null,
		season: null,
		episode_number: null,
		episode_name: null,
		identity_provenance: {}
	}))
};

/** Opens a row's placement editor and gives its episode select. */
async function editPlacement(ref: string): Promise<HTMLSelectElement> {
	return (await screen.findByLabelText(`Set placement for ${ref}`)) as HTMLSelectElement;
}

async function setRole(r: string | null) {
	((await import('$lib/stores/auth')) as unknown as { __setRole: (r: string | null) => void }).__setRole(r);
}

beforeEach(() => {
	vi.clearAllMocks();
	fetchIdentity.mockResolvedValue(applied);
});
afterEach(async () => {
	cleanup();
	await setRole('admin');
});

describe('EpisodeMatchPanel order and include all', () => {
	const refs = () => screen.getAllByLabelText(/^Set placement for/).map((s) => s.getAttribute('aria-label')?.slice(-3));

	it('lists the tracks in episode order, with the unplaced last', async () => {
		const episodes = [2, 3, null, 1, 4, 5];
		fetchIdentity.mockResolvedValue({
			...applied,
			tracks: applied.tracks!.map((t, i) => ({
				...t,
				role: episodes[i] ? 'episode' : null,
				episode_number: episodes[i]
			}))
		});
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await screen.findByText('5 of 6 tracks placed');
		expect(refs()).toEqual(['t03', 't00', 't01', 't04', 't05', 't02']);
	});

	it('saves every tick at once and reloads', async () => {
		const onchanged = vi.fn();
		const some = tracks.map((t, i) => ({ ...t, excluded: i > 3 }));
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks: some, matching: false, onchanged } });
		await fireEvent.click(await screen.findByRole('checkbox', { name: 'Include every track' }));
		expect(patchJob).toHaveBeenCalledWith('job_1', {
			tracks: [
				{ track_id: 'trk_4', excluded: false },
				{ track_id: 'trk_5', excluded: false }
			]
		});
		await waitFor(() => expect(onchanged).toHaveBeenCalled());
	});

	it('leaves out a track MakeMKV cannot rip, and locks its own box', async () => {
		const some = tracks.map((t, i) => ({ ...t, excluded: i > 3, unrippable: i === 4 }));
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks: some, matching: false } });
		const all = (await screen.findByRole('checkbox', { name: 'Include every track' })) as HTMLInputElement;
		expect(screen.getByRole('checkbox', { name: 'Include t04' })).toBeDisabled();
		expect(screen.getByRole('checkbox', { name: 'Include t05' })).toBeEnabled();
		await fireEvent.click(all);
		expect(patchJob).toHaveBeenCalledWith('job_1', { tracks: [{ track_id: 'trk_5', excluded: false }] });
	});

	it('says nothing on the next job when saving them fails after the job changed', async () => {
		let fail: (e: Error) => void = () => {};
		vi.mocked(patchJob).mockReturnValueOnce(new Promise((_, reject) => (fail = reject)));
		const { rerender } = renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await fireEvent.click(await screen.findByRole('checkbox', { name: 'Include every track' }));
		await rerender({ job: job({ id: 'job_2' }), tracks, matching: false });
		fail(new Error('boom'));
		await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Include every track' })).toBeEnabled());
		expect(screen.queryByText(/Could not update the tracks/)).not.toBeInTheDocument();
	});

	it('offers to try again when saving them fails', async () => {
		vi.mocked(patchJob).mockRejectedValueOnce(new Error('boom'));
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await fireEvent.click(await screen.findByRole('checkbox', { name: 'Include every track' }));
		expect(await screen.findByText('Could not update the tracks (boom).')).toBeInTheDocument();
		await fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(2));
		await waitFor(() => expect(screen.queryByText(/Could not update the tracks/)).not.toBeInTheDocument());
	});
});

describe('EpisodeMatchPanel', () => {
	it('applied: status line and rows, the source values unmarked and with no number', async () => {
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		expect(await screen.findByText('6 of 6 tracks placed')).toBeInTheDocument();
		expect(screen.queryByText('Guess')).toBeNull();
		expect(placements()).toContain('s1e4');
		expect(screen.queryByText('0.90')).toBeNull();
		expect(screen.queryByRole('columnheader', { name: 'Origin' })).toBeNull();
		expect(screen.queryByRole('columnheader', { name: 'Conf.' })).toBeNull();
		expect(screen.getByText("Unmarked values are TMDb's.", { exact: false })).toBeInTheDocument();
	});

	it("TheDiscDB's placements read as an exact disc match, not No match", async () => {
		fetchIdentity.mockResolvedValue({
			...applied,
			sources: { 'placement:disc_map': { status: 'ok' } },
			tracks: applied.tracks!.map((t) => ({ ...t, identity_provenance: { episode_number: 'placement:disc_map' } }))
		});
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		expect(await screen.findByText('6 of 6 tracks placed, exact disc match')).toBeInTheDocument();
		expect(screen.queryByText('No match')).toBeNull();
		expect(screen.getAllByText('TheDiscDB')[0]).toHaveClass('chip');
	});

	it('a disc TheDiscDB knows but placed no track of reads as No match, with the alert', async () => {
		fetchIdentity.mockResolvedValue({
			sources: { 'placement:disc_map': { status: 'ok' }, 'placement:episode_runtime:tmdb': { status: 'miss' } },
			pin: {},
			tracks: applied.tracks!.map((t) => ({
				track_id: t.track_id,
				source_ref: t.source_ref,
				identity_provenance: {},
				proposals: {}
			}))
		});
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		expect(await screen.findByText('No source could place these tracks')).toBeInTheDocument();
		expect(screen.getByText('No match')).toBeInTheDocument();
		expect(screen.getByText('0 of 6 tracks placed')).toBeInTheDocument();
		expect(screen.queryByText(/exact disc match/)).toBeNull();
	});

	it('shows the Automatic settings and the session output folder', async () => {
		vi.mocked(fetchNamingPreview).mockResolvedValueOnce({
			routed: true,
			session_name: 'TV HEVC',
			job_output_dir: '',
			job_output_name: '',
			items: [
				{ track_id: 'trk_0', output_path: 'TV/Kolchak/Season 01/a.mkv', output_dir: '', output_name: 'a.mkv' },
				{ track_id: 'trk_1', output_path: 'TV/Kolchak/Season 01/b.mkv', output_dir: '', output_name: 'b.mkv' }
			]
		});
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		expect(await screen.findByText('Apply confident matches on')).toBeInTheDocument();
		expect(screen.getByText('TV shows: 1 TheDiscDB, 2 TMDb, 3 TVmaze, 4 TVDB')).toBeInTheDocument();
		expect(screen.getByText('Tolerance 300 s')).toBeInTheDocument();
		expect(screen.getByRole('link', { name: 'Settings' })).toHaveAttribute(
			'href',
			'/settings#Identification/episode_sources'
		);
		expect(await screen.findByText('TV HEVC')).toBeInTheDocument();
		expect(screen.getByText('Kolchak/')).toBeInTheDocument();
	});

	it('shows each track’s output name from the naming preview', async () => {
		vi.mocked(fetchNamingPreview).mockResolvedValueOnce({
			routed: true,
			job_output_dir: '/media/tv',
			job_output_name: 'Kolchak',
			items: [
				{
					track_id: 'trk_3',
					output_path: '/media/tv/Kolchak/Season 01/Kolchak - S01E04 - Ep 4.mkv',
					output_dir: '/media/tv/Kolchak/Season 01',
					output_name: 'Kolchak - S01E04 - Ep 4.mkv'
				}
			]
		});
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		const name = await screen.findByRole('button', { name: 'Edit Output name for t03' });
		await waitFor(() => expect(name).toHaveTextContent('Kolchak - S01E04 - Ep 4'));
		expect(name.parentElement).toHaveAttribute('title', '/media/tv/Kolchak/Season 01/Kolchak - S01E04 - Ep 4.mkv');
	});

	it('a placement conflict lists both answers in the hold alert', async () => {
		fetchIdentity.mockResolvedValueOnce({
			...applied,
			conflicts: [
				{
					track_ref: 't02',
					scan_source: 'placement:episode_runtime:tmdb',
					post_rip_source: 'placement:episode_runtime:tvmaze'
				}
			]
		});
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		const alert = await screen.findByTestId('placement-conflict');
		expect(alert).toHaveClass('alert-warning');
		expect(alert.querySelector('svg')).toHaveAttribute('data-icon', 'warning');
		expect(alert).toHaveTextContent('Two matches disagree on one track');
		expect(alert).toHaveTextContent('From the disc scan: TMDb');
		expect(alert).toHaveTextContent('After the rip: TVmaze');
	});

	it('a conflict on a guess shows the conflict first, then the guess', async () => {
		const pair = { scan_source: 'placement:episode_runtime:tmdb', post_rip_source: 'placement:disc_map' };
		fetchIdentity.mockResolvedValueOnce({
			...applied,
			sources: { 'placement:episode_runtime:tmdb': { status: 'ok', suggestion: true } },
			conflicts: [
				{ track_ref: 't01', ...pair },
				{ track_ref: 't02', ...pair }
			]
		});
		renderComponent(EpisodeMatchPanel, { props: { job: job({ episodes_unsure: true }), tracks, matching: false } });
		const guess = await screen.findByText('This match is a guess.');
		const conflict = screen.getByTestId('placement-conflict');
		expect(conflict).toHaveTextContent('Two matches disagree on 2 tracks');
		expect(conflict).toHaveTextContent('After the rip: TheDiscDB');
		expect(conflict.compareDocumentPosition(guess) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
	});

	it('the switcher lists every source in the settings order with its result', async () => {
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		const group = await screen.findByRole('group', { name: 'Episode sources' });
		const names = within(group)
			.getAllByRole('button')
			.map((b) => b.textContent?.replace(/\s+/g, ' ').trim());
		expect(names).toEqual([
			'TheDiscDB rank 1, Not run',
			'TMDb Applied, rank 2, 6 of 6, 0.90',
			'TVmaze rank 3, 0 of 6',
			'TVDB rank 4, Not run'
		]);
	});

	it('the switcher leaves out non-episode sources like manual', async () => {
		fetchIdentity.mockResolvedValue({ ...applied, sources: { ...applied.sources, manual: { status: 'ok' } } });
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		const group = await screen.findByRole('group', { name: 'Episode sources' });
		expect(within(group).getAllByRole('button')).toHaveLength(4);
		expect(within(group).queryByText(/manual/i)).toBeNull();
	});

	it('pick the series first when the job has no series', async () => {
		const onsearchseries = vi.fn();
		renderComponent(EpisodeMatchPanel, {
			props: { job: job({ has_series: false }), tracks, matching: false, onsearchseries }
		});
		expect(screen.getByText('Pick the series first')).toBeInTheDocument();
		await fireEvent.click(await screen.findByRole('button', { name: 'Search for the series' }));
		expect(onsearchseries).toHaveBeenCalled();
		expect(fetchIdentity).not.toHaveBeenCalled();
	});

	it('hides pickers and re-run while matching', async () => {
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: true } });
		expect(await screen.findByText(/Matching episodes/)).toBeInTheDocument();
		expect(screen.getAllByText('Waiting for matcher').length).toBe(tracks.length);
		expect(screen.queryByRole('group', { name: 'Episode sources' })).toBeNull();
		expect(screen.queryByLabelText(/^Set placement for/)).toBeNull();
	});

	it('guest sees rows but no controls', async () => {
		await setRole('guest');
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		expect(await screen.findByText('6 of 6 tracks placed')).toBeInTheDocument();
		expect(screen.getByText(/View only/)).toBeInTheDocument();
		const group = screen.getByRole('group', { name: 'Episode sources' });
		for (const b of within(group).getAllByRole('button')) expect(b).toBeDisabled();
		expect(screen.queryByText(/pick one to preview it/)).toBeNull();
		expect(screen.queryByRole('button', { name: 'Clear episodes' })).toBeNull();
		expect(screen.queryByLabelText(/^Set placement for/)).toBeNull();
	});

	it('guest never sees the series search button', async () => {
		await setRole('guest');
		renderComponent(EpisodeMatchPanel, { props: { job: job({ has_series: false }), tracks, matching: false } });
		expect(screen.getByText('Pick the series first')).toBeInTheDocument();
		expect(screen.queryByRole('button', { name: 'Search for the series' })).toBeNull();
	});

	it('unavailable when every episode source is off in Settings', async () => {
		const off = {
			status: 'skipped',
			detail: 'no tmdb key configured',
			unusable_reason: 'no tmdb key configured'
		} as const;
		fetchIdentity.mockResolvedValue({
			sources: {
				'placement:episode_runtime:tmdb': off,
				'placement:episode_runtime:tvmaze': off,
				'placement:episode_runtime:tvdb': off
			},
			pin: {},
			tracks: []
		});
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		const title = await screen.findByText('No episode source is set up');
		expect(title.closest('.alert')).toHaveClass('alert-warning');
		expect(title.closest('.alert')?.querySelector('svg')).toHaveAttribute('data-icon', 'warning');
		expect(screen.getByRole('link', { name: /Settings/ })).toHaveAttribute(
			'href',
			'/settings#Identification/episode_sources'
		);
		expect(screen.getByRole('link', { name: /Settings/ })).toHaveTextContent('Settings > Identification > Identity');
	});

	it('a guess: amber chip, one-line reason, rows placed, nothing to accept', async () => {
		fetchIdentity.mockResolvedValue({
			...applied,
			sources: { 'placement:episode_runtime:tmdb': { status: 'ok', suggestion: true } }
		});
		renderComponent(EpisodeMatchPanel, { props: { job: job({ episodes_unsure: true }), tracks, matching: false } });
		expect(await screen.findByText('This match is a guess.')).toBeInTheDocument();
		expect(screen.getByText('Guess')).toBeInTheDocument();
		expect(screen.getByText('6 of 6 tracks placed')).toBeInTheDocument();
		expect(screen.getAllByText('guess 0.90')).toHaveLength(5);
		expect(screen.queryByRole('button', { name: /Accept/ })).toBeNull();
		expect(screen.queryByText(/pinned/i)).toBeNull();
		expect(await sourceButton('TVmaze')).toBeEnabled();
		expect(screen.getByRole('button', { name: 'Clear episodes' })).toBeInTheDocument();
	});

	it('a pin shows in the header with Unpin, which unpins, reloads and tells the owner', async () => {
		const onchanged = vi.fn();
		fetchIdentity.mockResolvedValue({ ...applied, pin: { episode: 'placement:episode_runtime:tmdb' } });
		vi.mocked(unpinIdentity).mockResolvedValue(applied);
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false, onchanged } });
		expect(await screen.findByText('6 of 6 tracks placed')).toBeInTheDocument();
		expect(screen.getByText('pinned for this job')).toBeInTheDocument();
		expect(await sourceButton('TMDb')).toHaveTextContent('Pinned, rank 2');
		const before = fetchIdentity.mock.calls.length;
		fetchIdentity.mockResolvedValue(applied);
		await fireEvent.click(screen.getByRole('button', { name: 'Unpin' }));
		expect(unpinIdentity).toHaveBeenCalledWith('job_1');
		await waitFor(() => expect(fetchIdentity.mock.calls.length).toBe(before + 1));
		await waitFor(() => expect(onchanged).toHaveBeenCalledTimes(1));
		expect(await screen.findByText('6 of 6 tracks placed')).toBeInTheDocument();
		await waitFor(() => expect(screen.queryByText('pinned for this job')).toBeNull());
	});

	it('a failed unpin shows on the error line and keeps the pin', async () => {
		fetchIdentity.mockResolvedValue({ ...applied, pin: { episode: 'placement:episode_runtime:tmdb' } });
		vi.mocked(unpinIdentity).mockRejectedValueOnce(new Error('HTTP 500'));
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await fireEvent.click(await screen.findByRole('button', { name: 'Unpin' }));
		expect(await screen.findByRole('alert')).toHaveTextContent('Could not unpin TMDb (HTTP 500).');
		expect(screen.getByText('pinned for this job')).toBeInTheDocument();
	});

	it('a second Unpin while one is running sends nothing more', async () => {
		fetchIdentity.mockResolvedValue({ ...applied, pin: { episode: 'placement:episode_runtime:tmdb' } });
		const gate = deferred<IdentityView>();
		vi.mocked(unpinIdentity).mockReturnValue(gate.promise);
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		const button = await screen.findByRole('button', { name: 'Unpin' });
		await fireEvent.click(button);
		expect(button).toBeDisabled();
		expect(button).toHaveTextContent('Unpinning...');
		await fireEvent.click(button);
		expect(unpinIdentity).toHaveBeenCalledTimes(1);
		gate.resolve(applied);
		await waitFor(() => expect(button).toBeEnabled());
	});

	it('an unpin that answers after the job changed tells nobody', async () => {
		const onchanged = vi.fn();
		fetchIdentity.mockResolvedValue({ ...applied, pin: { episode: 'placement:episode_runtime:tmdb' } });
		const gate = deferred<IdentityView>();
		vi.mocked(unpinIdentity).mockReturnValue(gate.promise);
		const { rerender } = renderComponent(EpisodeMatchPanel, {
			props: { job: job({ id: 'job_A' }), tracks, matching: false, onchanged }
		});
		await fireEvent.click(await screen.findByRole('button', { name: 'Unpin' }));
		await rerender({ job: job({ id: 'job_B' }), tracks, matching: false, onchanged });
		await waitFor(() => expect(fetchIdentity).toHaveBeenLastCalledWith('job_B'));
		const loads = fetchIdentity.mock.calls.length;
		gate.resolve(applied);
		await new Promise((r) => setTimeout(r, 0));
		expect(onchanged).not.toHaveBeenCalled();
		expect(fetchIdentity.mock.calls.length).toBe(loads);
	});

	it('an unpin that fails after the job changed shows no error', async () => {
		fetchIdentity.mockResolvedValue({ ...applied, pin: { episode: 'placement:episode_runtime:tmdb' } });
		const gate = deferred<IdentityView>();
		vi.mocked(unpinIdentity).mockReturnValue(gate.promise);
		const { rerender } = renderComponent(EpisodeMatchPanel, {
			props: { job: job({ id: 'job_A' }), tracks, matching: false }
		});
		await fireEvent.click(await screen.findByRole('button', { name: 'Unpin' }));
		await rerender({ job: job({ id: 'job_B' }), tracks, matching: false });
		gate.reject(new Error('HTTP 500'));
		await new Promise((r) => setTimeout(r, 0));
		expect(screen.queryByRole('alert')).toBeNull();
	});

	it('guests see the pin without Unpin', async () => {
		await setRole('guest');
		fetchIdentity.mockResolvedValue({ ...applied, pin: { episode: 'placement:episode_runtime:tmdb' } });
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		expect(await screen.findByText('pinned for this job')).toBeInTheDocument();
		expect(screen.queryByRole('button', { name: 'Unpin' })).toBeNull();
	});

	it('no match names the sources that failed', async () => {
		fetchIdentity.mockResolvedValue({
			sources: {
				'placement:episode_runtime:tmdb': { status: 'miss', detail: 'no runtimes matched' },
				'placement:episode_runtime:tvmaze': { status: 'error', detail: 'HTTP 502' }
			},
			pin: {},
			tracks: []
		});
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		const title = await screen.findByText('No source could place these tracks');
		expect(title.closest('.alert')).toHaveClass('alert-info');
		expect(title.closest('.alert')?.querySelector('svg')).toHaveAttribute('data-icon', 'info');
		expect(screen.getByText('No match')).toBeInTheDocument();
		expect(screen.getByText('TVmaze failed: HTTP 502')).toBeInTheDocument();
		expect(screen.getByText('0 of 6 tracks placed')).toBeInTheDocument();
	});

	it('stacks the rows as cards on a phone', async () => {
		const real = globalThis.matchMedia;
		globalThis.matchMedia = ((q: string) => ({ ...real(q), matches: q.includes('max-width: 639px') })) as typeof real;
		try {
			renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
			expect(await screen.findByText('6 of 6 tracks placed')).toBeInTheDocument();
			expect(screen.queryByRole('table')).toBeNull();
			expect(screen.getAllByLabelText(/^Set placement for/)[0].closest('li')).not.toBeNull();
		} finally {
			globalThis.matchMedia = real;
		}
	});

	it('reload() refetches the identity', async () => {
		const { component } = renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await screen.findByText('6 of 6 tracks placed');
		const before = fetchIdentity.mock.calls.length;
		await (component as unknown as { reload: () => Promise<void> }).reload();
		expect(fetchIdentity.mock.calls.length).toBe(before + 1);
	});
});

const tvmazePreview: MatchPreview = previewOver(applied, [
	{
		source_id: 'placement:episode_runtime:tvmaze',
		matches: [{ source_ref: 't00', season: 1, episode: 2, episode_name: 'Ep 2', confidence: 0.81 }]
	}
]);

/** Each row's placement, as its episode select holds it. */
const placements = () => screen.getAllByLabelText(/^Set placement for/).map((s) => (s as HTMLSelectElement).value);

/** A source's button in the switcher, by its label. */
async function sourceButton(label: string): Promise<HTMLElement> {
	const group = await screen.findByRole('group', { name: 'Episode sources' });
	return within(group).getByRole('button', { name: new RegExp(`^${label} `) });
}

/** Clicks a source in the switcher, which previews it. */
async function pickSource(label: string) {
	await fireEvent.click(await sourceButton(label));
}

// The re-run form's own season option (each row has a season select too).
async function rerunSeasonOption(name: string) {
	return within(await screen.findByLabelText('Season')).findByRole('option', { name });
}

async function pickSeason(value: string) {
	if (value !== 'scan') await rerunSeasonOption(`Season ${value}`);
	await fireEvent.change(screen.getByLabelText('Season'), { target: { value } });
}

describe('EpisodeMatchPanel actions', () => {
	it('previews then applies', async () => {
		vi.mocked(matchIdentity).mockResolvedValueOnce(tvmazePreview).mockResolvedValueOnce({ outcomes: [] });
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1, disc_number: 1 }), tracks, matching: false } });
		await pickSource('TVmaze');
		expect(matchIdentity).toHaveBeenCalledWith(
			'job_1',
			expect.objectContaining({ source: 'tvmaze', season: 1, disc_number: 1, apply: false })
		);
		expect(vi.mocked(matchIdentity).mock.calls[0][1]).not.toHaveProperty('tolerance');
		expect(await screen.findByText(/1 track changes if you apply TVmaze/)).toBeInTheDocument();
		expect(screen.getByText('Nothing is saved yet.', { exact: false })).toBeInTheDocument();
		expect(
			screen.getByText(/Applying pins TVmaze for this job: it outranks TMDb and your settings order here/)
		).toBeInTheDocument();
		expect(screen.getByRole('columnheader', { name: 'TVmaze proposes' })).toBeInTheDocument();
		expect(screen.getAllByText('changed')).toHaveLength(1);
		expect(await sourceButton('TVmaze')).toHaveTextContent('Previewing, rank 3, 1 of 6');
		expect(await sourceButton('TVmaze')).toHaveAttribute('aria-pressed', 'true');
		const before = fetchIdentity.mock.calls.length;
		await fireEvent.click(screen.getByRole('button', { name: 'Pin and apply TVmaze' }));
		expect(matchIdentity).toHaveBeenLastCalledWith('job_1', expect.objectContaining({ source: 'tvmaze', apply: true }));
		await waitFor(() => expect(fetchIdentity.mock.calls.length).toBe(before + 1));
		expect(screen.queryByText(/tracks? changes? if you apply/)).toBeNull();
	});

	it('sends the disc typed in the options', async () => {
		vi.mocked(matchIdentity).mockResolvedValueOnce(tvmazePreview);
		renderComponent(EpisodeMatchPanel, {
			props: { job: job({ season: 2, disc_number: 3 }), tracks, matching: false }
		});
		await pickSource('TMDb');
		await fireEvent.input(screen.getByLabelText('Disc'), { target: { value: '5' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Preview again' }));
		expect(matchIdentity).toHaveBeenLastCalledWith('job_1', {
			source: 'tmdb',
			season: 2,
			disc_number: 5,
			apply: false
		});
	});

	it('counts a track the apply takes the episode off as changing, never as kept by its source', async () => {
		// TVmaze matches t00 where it is; applying it replaces TMDb's result, so t03 turns into an extra.
		const fewer: MatchPreview = {
			outcomes: [
				{
					source_id: 'placement:episode_runtime:tvmaze',
					matches: [{ source_ref: 't00', season: 1, episode: 1, episode_name: 'Ep 1', confidence: 0.9 }]
				}
			],
			placements: { ...previewOver(applied, []).placements, trk_3: { role: 'extra' } }
		};
		vi.mocked(matchIdentity).mockResolvedValueOnce(fewer);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		await pickSource('TVmaze');
		expect(await screen.findByText(/1 track changes if you apply TVmaze/)).toBeInTheDocument();
		const dropped = screen.getByText('t03', { selector: 'td' }).closest('tr') as HTMLElement;
		expect(within(dropped).getAllByRole('cell')[2]).toHaveTextContent('Extra');
		expect(within(dropped).getAllByRole('cell')[2]).not.toHaveTextContent('keeps it');
	});

	it('sends the tolerance only when one is given', async () => {
		vi.mocked(matchIdentity).mockResolvedValueOnce(tvmazePreview);
		renderComponent(EpisodeMatchPanel, {
			props: { job: job({ season: 2, disc_number: 3 }), tracks, matching: false }
		});
		await pickSource('TMDb');
		await fireEvent.input(screen.getByLabelText('Tolerance (s)'), { target: { value: '120' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Preview again' }));
		expect(matchIdentity).toHaveBeenLastCalledWith('job_1', {
			source: 'tmdb',
			season: 2,
			disc_number: 3,
			tolerance: 120,
			apply: false
		});
	});

	it('discard and field changes drop the preview', async () => {
		vi.mocked(matchIdentity).mockResolvedValue(tvmazePreview);
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await pickSource('TVmaze');
		await screen.findByText(/1 track changes/);
		await fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
		expect(screen.queryByText(/1 track changes/)).toBeNull();
		expect(screen.queryByRole('button', { name: 'Preview again' })).toBeNull();
		// Discard is local: the one request was the preview, and nothing is applied.
		expect(matchIdentity).toHaveBeenCalledTimes(1);
		expect(fetchIdentity).toHaveBeenCalledTimes(1);
		await pickSource('TVmaze');
		await screen.findByText(/1 track changes/);
		await pickSeason('2');
		await waitFor(() => expect(screen.queryByText(/1 track changes/)).toBeNull());
	});

	it('disables a source whose provider the backend says cannot be asked', async () => {
		// The backend's own skip detail and the typed reason it states for an unconfigured provider.
		const unusable = { status: 'skipped', detail: 'no tvdb key configured', unusable_reason: 'no tvdb key configured' };
		fetchIdentity.mockResolvedValue({
			...applied,
			sources: { ...applied.sources, 'placement:episode_runtime:tvdb': unusable }
		});
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		const tvdb = await sourceButton('TVDB');
		expect(tvdb).toBeDisabled();
		expect(tvdb).toHaveTextContent('Not set up');
		expect(await sourceButton('TVmaze')).toBeEnabled();
	});

	it('keeps the current placement when preview fails', async () => {
		vi.mocked(matchIdentity).mockRejectedValueOnce(new Error('HTTP 502')).mockResolvedValueOnce(tvmazePreview);
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await pickSource('TVmaze');
		const alert = await screen.findByRole('alert');
		expect(alert).toHaveTextContent("TVmaze didn't answer (HTTP 502)");
		expect(alert).toHaveTextContent("still TMDb's");
		expect(placements()).toContain('s1e1');
		await fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
		expect(matchIdentity).toHaveBeenCalledTimes(2);
		expect(vi.mocked(matchIdentity).mock.calls[1]).toEqual(vi.mocked(matchIdentity).mock.calls[0]);
		expect(await screen.findByText(/1 track changes/)).toBeInTheDocument();
		expect(screen.queryByRole('alert')).toBeNull();
	});

	it('Clear episodes forgets the match and shows no match with the sources at hand', async () => {
		const onchanged = vi.fn();
		vi.mocked(clearEpisodeMatch).mockResolvedValue({ sources: {}, pin: {}, tracks: [] });
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false, onchanged } });
		await fireEvent.click(await screen.findByRole('button', { name: 'Clear episodes' }));
		expect(clearEpisodeMatch).toHaveBeenCalledWith('job_1');
		expect(await screen.findByText('No match')).toBeInTheDocument();
		expect(screen.getByText('0 of 6 tracks placed')).toBeInTheDocument();
		expect(await sourceButton('TMDb')).toBeEnabled();
		expect(screen.queryByRole('button', { name: 'Clear episodes' })).toBeNull();
		expect(screen.queryByText('No episode source is set up')).toBeNull();
		await waitFor(() => expect(onchanged).toHaveBeenCalledTimes(1));
	});

	it('guests can pick no source and get no Clear episodes on a guess', async () => {
		await setRole('guest');
		fetchIdentity.mockResolvedValue({
			...applied,
			sources: { 'placement:episode_runtime:tmdb': { status: 'ok', suggestion: true } }
		});
		renderComponent(EpisodeMatchPanel, { props: { job: job({ episodes_unsure: true }), tracks, matching: false } });
		expect(await screen.findByText('Guess')).toBeInTheDocument();
		expect(await sourceButton('TVmaze')).toBeDisabled();
		expect(screen.queryByRole('button', { name: 'Clear episodes' })).toBeNull();
	});

	it('shows the preview inline with the old placement struck through on a phone', async () => {
		const real = globalThis.matchMedia;
		globalThis.matchMedia = ((q: string) => ({ ...real(q), matches: q.includes('max-width: 639px') })) as typeof real;
		vi.mocked(matchIdentity).mockResolvedValueOnce(tvmazePreview);
		try {
			renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
			await pickSource('TVmaze');
			await screen.findByText(/1 track changes/);
			const struck = screen.getByText('S01E01').closest('s');
			expect(struck).not.toBeNull();
			expect(struck?.parentElement).toHaveTextContent('S01E02');
			expect(struck?.parentElement).toHaveTextContent('changed');
		} finally {
			globalThis.matchMedia = real;
		}
	});
});

const kolchakS1 = {
	source_id: 'placement:episode_runtime:tmdb',
	show_id: '5084',
	season: 1,
	episodes: [
		{ number: 4, name: 'The Vampire', runtime_s: 3060 },
		{ number: 1, name: 'The Night Stalker', runtime_s: 4440, special: true }
	]
};

describe('EpisodeMatchPanel set by hand', () => {
	beforeEach(() => vi.mocked(fetchEpisodes).mockResolvedValue(kolchakS1));

	it('sets a track to Extra by hand', async () => {
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		const select = await editPlacement('t04');
		await waitFor(() => expect(screen.getAllByText(/E04 The Vampire, 51m/).length).toBeGreaterThan(0));
		const before = fetchIdentity.mock.calls.length;
		await fireEvent.change(select, { target: { value: 'extra' } });
		expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_4', { role: 'extra' });
		await waitFor(() => expect(fetchIdentity.mock.calls.length).toBe(before + 1));
	});

	it('picks an episode by hand', async () => {
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		const select = await editPlacement('t03');
		await waitFor(() => expect(screen.getAllByText(/E04 The Vampire/).length).toBeGreaterThan(0));
		await fireEvent.change(select, { target: { value: 's1e4' } });
		expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_3', {
			role: 'episode',
			season: 1,
			episode_number: 4,
			episode_name: 'The Vampire'
		});
	});

	it("clears a placement picked back to Not placed, as the operator's", async () => {
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		const select = await editPlacement('t03');
		await waitFor(() => expect(select.value).toBe('s1e4'));
		await fireEvent.change(select, { target: { value: '' } });
		expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_3', {
			role: null,
			season: null,
			episode_number: null,
			episode_number_end: null,
			episode_name: null
		});
	});

	it('lists specials as season 0 and offers every extra role', async () => {
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		const select = (await editPlacement('t00')) as HTMLSelectElement;
		await waitFor(() => expect(select.options.length).toBe(11));
		// The picker shows t00's own placement first (the list does not offer it
		// here); t03 holds S01E04, so it is marked used, in its place before the special.
		expect(select.value).toBe('s1e1');
		expect([...select.options].map((o) => [o.value, o.text])).toEqual([
			['', 'Not placed'],
			['s1e1', 'S01E01 Ep 1'],
			['s1e4', 'E04 The Vampire, 51m (used)'],
			['s0e1', 'S00E01 The Night Stalker, 74m, special'],
			['trailer', 'Trailer'],
			['featurette', 'Featurette'],
			['deleted_scene', 'Deleted scene'],
			['behind_the_scenes', 'Behind the scenes'],
			['interview', 'Interview'],
			['short', 'Short'],
			['extra', 'Extra']
		]);
		await fireEvent.change(select, { target: { value: 's0e1' } });
		expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_0', {
			role: 'episode',
			season: 0,
			episode_number: 1,
			episode_name: 'The Night Stalker'
		});
	});

	it('jumps an unplaced row to the next free episode when its list opens, saving it once picked', async () => {
		fetchIdentity.mockResolvedValue(unplaced);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		const select = await editPlacement('t00');
		await waitFor(() => expect(select.options.length).toBeGreaterThan(2));
		expect(select.value).toBe('');
		await fireEvent.mouseDown(select);
		expect(select.value).toBe('s1e4');
		expect(updateTrack).not.toHaveBeenCalled();
		await fireEvent.keyDown(select, { key: 'Enter' });
		expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_0', {
			role: 'episode',
			season: 1,
			episode_number: 4,
			episode_name: 'The Vampire'
		});
	});

	it('suggests the episode after the title before it on the disc, not after the highest one placed', async () => {
		// t01 sits between E01 and E03 on the disc; the shown order puts it below E05.
		const gap = { ...applied, tracks: applied.tracks!.map((t, i) => (i === 1 ? unplaced.tracks![1] : t)) };
		fetchIdentity.mockResolvedValue(gap);
		const episodes = [1, 2, 3, 4, 5, 6].map((number) => ({ number, name: `Ep ${number}`, runtime_s: 3000 }));
		vi.mocked(fetchEpisodes).mockResolvedValue({ ...kolchakS1, episodes });
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		const select = await editPlacement('t01');
		await waitFor(() => expect(select.options.length).toBeGreaterThan(6));
		await fireEvent.mouseDown(select);
		expect(select.value).toBe('s1e2');
	});

	it('keeps the placement on screen when clearing it fails, with the failure on the row', async () => {
		vi.mocked(updateTrack).mockRejectedValueOnce(new Error('boom'));
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		const select = await editPlacement('t03');
		await waitFor(() => expect(select.value).toBe('s1e4'));
		await fireEvent.change(select, { target: { value: '' } });
		expect((await screen.findByRole('alert')).closest('tr')).toHaveTextContent('Not saved: boom');
		await waitFor(() => expect(select.value).toBe('s1e4'));
	});

	it('opens a placed row on its own episode', async () => {
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		const select = await editPlacement('t03');
		await waitFor(() => expect(select.options.length).toBeGreaterThan(2));
		expect(select.value).toBe('s1e4');
	});

	it('loads the episode list once per source and season', async () => {
		fetchIdentity.mockResolvedValue(unplaced);
		const { component } = renderComponent(EpisodeMatchPanel, {
			props: { job: job({ season: 2 }), tracks, matching: false }
		});
		await editPlacement('t00');
		await (component as unknown as { reload: () => Promise<void> }).reload();
		await waitFor(() => expect(fetchEpisodes).toHaveBeenCalledTimes(1));
		expect(fetchEpisodes).toHaveBeenCalledWith('job_1', 'tmdb', 2);
	});

	it('fetches no episode list while the job has no season', async () => {
		fetchIdentity.mockResolvedValue(unplaced);
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await editPlacement('t00');
		await new Promise((r) => setTimeout(r, 0));
		expect(fetchEpisodes).not.toHaveBeenCalled();
	});

	it('reverts a hand-set row', async () => {
		const handSet = structuredClone(applied);
		handSet.tracks![5].identity_provenance = { role: 'manual' };
		fetchIdentity.mockResolvedValue(handSet);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		await fireEvent.click(await screen.findByRole('button', { name: 'Revert' }));
		expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_5', {
			revert_fields: ['role', 'season', 'episode_number', 'episode_number_end', 'episode_name']
		});
	});

	it('reverts an output name set by hand on a row the sources placed', async () => {
		const named = structuredClone(applied);
		named.tracks![5].identity_provenance = { custom_filename: 'manual' };
		fetchIdentity.mockResolvedValue(named);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		await fireEvent.click(await screen.findByRole('button', { name: 'Revert' }));
		expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_5', { revert_fields: ['custom_filename'] });
	});

	it('reverts a hand-set placement and output name together', async () => {
		const handSet = structuredClone(applied);
		handSet.tracks![5].identity_provenance = { role: 'manual', custom_filename: 'manual' };
		fetchIdentity.mockResolvedValue(handSet);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		await fireEvent.click(await screen.findByRole('button', { name: 'Revert' }));
		expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_5', {
			revert_fields: ['role', 'season', 'episode_number', 'episode_number_end', 'episode_name', 'custom_filename']
		});
	});

	it("saves a typed output name as the track's own, and an emptied one back to the template's", async () => {
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		await fireEvent.click(await screen.findByRole('button', { name: 'Edit Output name for t03' }));
		let input = screen.getByLabelText('Output name for t03');
		await fireEvent.input(input, { target: { value: '  Kolchak vampire  ' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_3', { custom_filename: 'Kolchak vampire' });
		await fireEvent.click(await screen.findByRole('button', { name: 'Edit Output name for t03' }));
		input = screen.getByLabelText('Output name for t03');
		await fireEvent.input(input, { target: { value: 'x' } });
		await fireEvent.input(input, { target: { value: ' ' } });
		await fireEvent.blur(input);
		expect(updateTrack).toHaveBeenLastCalledWith('job_1', 'trk_3', { revert_fields: ['custom_filename'] });
	});

	it("saves a typed output name with the previewed name's extension, so a dot in it is not read as one", async () => {
		vi.mocked(fetchNamingPreview).mockResolvedValueOnce({
			routed: true,
			job_output_dir: 'TV/Mr. Robot',
			job_output_name: 'Mr. Robot',
			items: [
				{
					track_id: 'trk_3',
					output_path: 'TV/Mr. Robot/Season 01/Mr. Robot - S01E04.mkv',
					output_dir: 'TV/Mr. Robot/Season 01',
					output_name: 'Mr. Robot - S01E04.mkv'
				}
			]
		});
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		const name = await screen.findByRole('button', { name: 'Edit Output name for t03' });
		await waitFor(() => expect(name).toHaveTextContent('Mr. Robot - S01E04'));
		await fireEvent.click(name);
		const input = screen.getByLabelText('Output name for t03');
		expect(input).toHaveValue('Mr. Robot - S01E04');
		await fireEvent.input(input, { target: { value: 'Mr. Robot - S01E04 Da3m0ns' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_3', { custom_filename: 'Mr. Robot - S01E04 Da3m0ns.mkv' });
	});

	it('shows a failed name save on its row and keeps the saved name', async () => {
		vi.mocked(updateTrack).mockRejectedValueOnce(new Error('HTTP 500'));
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		await fireEvent.click(await screen.findByRole('button', { name: 'Edit Output name for t03' }));
		const input = screen.getByLabelText('Output name for t03');
		await fireEvent.input(input, { target: { value: 'Typed' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		const row = (await screen.findByRole('alert')).closest('tr');
		expect(row).toHaveTextContent('Not saved: HTTP 500');
		expect(
			await within(row as HTMLElement).findByRole('button', { name: 'Edit Output name for t03' })
		).toHaveTextContent('-');
	});

	it('hides the pickers while a preview is shown', async () => {
		vi.mocked(matchIdentity).mockResolvedValueOnce(tvmazePreview);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		await editPlacement('t00');
		await pickSource('TVmaze');
		await screen.findByText(/1 track changes/);
		expect(screen.queryByLabelText(/^Set placement for/)).toBeNull();
	});

	it('guests get no picker or revert', async () => {
		await setRole('guest');
		const handSet = structuredClone(applied);
		handSet.tracks![5].identity_provenance = { role: 'manual' };
		fetchIdentity.mockResolvedValue(handSet);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		expect((await screen.findAllByText('you')).length).toBeGreaterThan(0);
		expect(screen.queryByRole('button', { name: 'Revert' })).toBeNull();
		expect(screen.queryByLabelText(/^Set placement for/)).toBeNull();
		expect(fetchEpisodes).not.toHaveBeenCalled();
	});

	it('renders a full-width picker in phone cards', async () => {
		const real = globalThis.matchMedia;
		globalThis.matchMedia = ((q: string) => ({ ...real(q), matches: q.includes('max-width: 639px') })) as typeof real;
		try {
			renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
			const select = await editPlacement('t04');
			expect(select.closest('li')).not.toBeNull();
		} finally {
			globalThis.matchMedia = real;
		}
	});
});

function deferred<T>() {
	let resolve: (v: T) => void = () => {};
	let reject: (e: unknown) => void = () => {};
	const promise = new Promise<T>((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

describe('EpisodeMatchPanel loading and job changes', () => {
	it('shows a neutral loading line, not "unavailable", before the first fetch settles', async () => {
		const first = deferred<IdentityView>();
		fetchIdentity.mockReturnValue(first.promise);
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		expect(screen.getByText('Loading episodes...')).toBeInTheDocument();
		expect(screen.queryByText('No episode source is set up')).toBeNull();
		first.resolve(applied);
		expect(await screen.findByText('6 of 6 tracks placed')).toBeInTheDocument();
		expect(screen.queryByText('Loading episodes...')).toBeNull();
	});

	it('ignores a late identity for the previous job', async () => {
		const forA = deferred<IdentityView>();
		fetchIdentity.mockImplementation((id: string) => (id === 'job_A' ? forA.promise : Promise.resolve(applied)));
		const { rerender } = renderComponent(EpisodeMatchPanel, {
			props: { job: job({ id: 'job_A' }), tracks, matching: false }
		});
		await rerender({ job: job({ id: 'job_B' }), tracks, matching: false });
		expect(await screen.findByText('6 of 6 tracks placed')).toBeInTheDocument();
		forA.resolve({ ...applied, sources: { 'placement:episode_runtime:tvmaze': { status: 'ok', detail: 'late' } } });
		await new Promise((r) => setTimeout(r, 0));
		expect(await sourceButton('TMDb')).toHaveTextContent('Applied');
		expect(screen.getByText('6 of 6 tracks placed')).toBeInTheDocument();
	});

	it('resets the re-run panel and preview when the job changes', async () => {
		vi.mocked(matchIdentity).mockResolvedValueOnce(tvmazePreview);
		const { rerender } = renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await pickSource('TVmaze');
		await screen.findByText(/1 track changes/);
		await rerender({ job: job({ id: 'job_2' }), tracks, matching: false });
		await screen.findByText('6 of 6 tracks placed');
		expect(screen.queryByText(/1 track changes/)).toBeNull();
		expect(screen.queryByLabelText('Tolerance (s)')).toBeNull();
		expect(await sourceButton('TVmaze')).toHaveAttribute('aria-pressed', 'false');
	});

	it('drops a preview whose form changed while it was in flight; apply sends the previewed request', async () => {
		const slow = deferred<MatchPreview>();
		vi.mocked(matchIdentity).mockReturnValueOnce(slow.promise);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ disc_number: 1 }), tracks, matching: false } });
		await pickSource('TVmaze');
		await pickSeason('2');
		slow.resolve(tvmazePreview);
		await new Promise((r) => setTimeout(r, 0));
		expect(screen.queryByText(/track changes? if you apply/)).toBeNull();

		vi.mocked(matchIdentity).mockResolvedValueOnce(tvmazePreview).mockResolvedValueOnce({ outcomes: [] });
		await fireEvent.click(screen.getByRole('button', { name: 'Preview again' }));
		await screen.findByText(/1 track changes if you apply TVmaze/);
		const previewed = vi.mocked(matchIdentity).mock.calls[1][1];
		expect(previewed).toEqual({ source: 'tvmaze', season: 2, disc_number: 1, apply: false });
		await fireEvent.click(screen.getByRole('button', { name: 'Pin and apply TVmaze' }));
		expect(vi.mocked(matchIdentity).mock.calls[2][1]).toEqual({ ...previewed, apply: true });
	});

	it('drops the preview when matching starts', async () => {
		vi.mocked(matchIdentity).mockResolvedValueOnce(tvmazePreview);
		const { rerender } = renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await pickSource('TVmaze');
		await screen.findByText(/1 track changes/);
		await rerender({ job: job(), tracks, matching: true });
		await rerender({ job: job(), tracks, matching: false });
		expect(screen.queryByText(/1 track changes/)).toBeNull();
		expect(screen.queryByText('changed')).toBeNull();
	});

	it('disables Clear episodes while the request runs', async () => {
		const slow = deferred<IdentityView>();
		vi.mocked(clearEpisodeMatch).mockReturnValue(slow.promise);
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		const button = await screen.findByRole('button', { name: 'Clear episodes' });
		await fireEvent.click(button);
		expect(screen.getByRole('button', { name: 'Clearing...' })).toBeDisabled();
		await fireEvent.click(screen.getByRole('button', { name: 'Clearing...' }));
		expect(clearEpisodeMatch).toHaveBeenCalledTimes(1);
		slow.resolve({ sources: {}, pin: {}, tracks: [] });
		expect(await screen.findByText('No match')).toBeInTheDocument();
	});
});

describe('EpisodeMatchPanel final review fixes', () => {
	it('the source options use the shared field-control class', async () => {
		vi.mocked(matchIdentity).mockResolvedValueOnce(tvmazePreview);
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await pickSource('TMDb');
		for (const label of ['Season', 'Disc', 'Tolerance (s)']) {
			expect(screen.getByLabelText(label)).toHaveClass('field-control');
		}
	});

	it('retries the episode list on a later reload after it failed', async () => {
		vi.mocked(fetchEpisodes).mockRejectedValueOnce(new Error('HTTP 502')).mockResolvedValue(kolchakS1);
		const { component } = renderComponent(EpisodeMatchPanel, {
			props: { job: job({ season: 1 }), tracks, matching: false }
		});
		await editPlacement('t00');
		await waitFor(() => expect(fetchEpisodes).toHaveBeenCalledTimes(1));
		await (component as unknown as { reload: () => Promise<void> }).reload();
		await waitFor(() => expect(fetchEpisodes).toHaveBeenCalledTimes(2));
		await waitFor(() => expect(screen.getAllByText(/E04 The Vampire/).length).toBeGreaterThan(0));
	});

	it('reloads the identity after an apply that came back with an error outcome', async () => {
		vi.mocked(matchIdentity)
			.mockResolvedValueOnce(tvmazePreview)
			.mockResolvedValueOnce({
				outcomes: [{ source_id: 'placement:episode_runtime:tvmaze', status: 'error', detail: 'HTTP 502' }]
			});
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await pickSource('TVmaze');
		await screen.findByText(/1 track changes/);
		fetchIdentity.mockResolvedValue({ ...applied, pin: { episode: 'placement:episode_runtime:tvmaze' } });
		const before = fetchIdentity.mock.calls.length;
		await fireEvent.click(screen.getByRole('button', { name: 'Pin and apply TVmaze' }));
		expect(await screen.findByRole('alert')).toHaveTextContent("TVmaze didn't answer (HTTP 502)");
		await waitFor(() => expect(fetchIdentity.mock.calls.length).toBe(before + 1));
		expect(await screen.findByText('6 of 6 tracks placed')).toBeInTheDocument();
		expect(screen.getByRole('alert')).toHaveTextContent("TVmaze didn't answer (HTTP 502)");
	});
});

const held = (summary: Record<string, unknown>): IdentityView => ({
	...applied,
	sources: { 'placement:episode_runtime:tmdb': { status: 'ok', suggestion: true, ...summary } }
});

describe('EpisodeMatchPanel season selection', () => {
	it('previews a picked source with no season when the job has none', async () => {
		vi.mocked(matchIdentity).mockResolvedValueOnce(tvmazePreview);
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await pickSource('TMDb');
		expect(matchIdentity).toHaveBeenCalledWith('job_1', { source: 'tmdb', apply: false });
		await rerunSeasonOption('Season 1');
		expect((screen.getByLabelText('Season') as HTMLSelectElement).value).toBe('');
		expect((screen.getByLabelText('Disc') as HTMLInputElement).value).toBe('');
	});

	it('preselects the job season', async () => {
		vi.mocked(matchIdentity).mockResolvedValueOnce(tvmazePreview);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 2 }), tracks, matching: false } });
		await pickSource('TMDb');
		expect(matchIdentity).toHaveBeenCalledWith('job_1', { source: 'tmdb', season: 2, apply: false });
		await rerunSeasonOption('Season 3');
		expect((screen.getByLabelText('Season') as HTMLSelectElement).value).toBe('2');
	});

	it('offers Scan all seasons and sends scan_seasons', async () => {
		vi.mocked(matchIdentity).mockResolvedValue(tvmazePreview);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 2 }), tracks, matching: false } });
		await pickSource('TMDb');
		await pickSeason('scan');
		await fireEvent.click(screen.getByRole('button', { name: 'Preview again' }));
		expect(matchIdentity).toHaveBeenLastCalledWith('job_1', expect.objectContaining({ scan_seasons: true }));
		expect(vi.mocked(matchIdentity).mock.lastCall?.[1]).not.toHaveProperty('season');
	});

	it('lists the seasons from the seasons endpoint', async () => {
		vi.mocked(matchIdentity).mockResolvedValue(tvmazePreview);
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await pickSource('TMDb');
		await rerunSeasonOption('Season 3');
		expect(fetchSeasons).toHaveBeenCalledWith('job_1', 'tmdb');
		const select = screen.getByLabelText('Season') as HTMLSelectElement;
		expect([...select.options].filter((o) => !o.disabled).map((o) => [o.value, o.text])).toEqual([
			['scan', 'Scan all seasons'],
			['0', 'Specials'],
			['1', 'Season 1'],
			['2', 'Season 2'],
			['3', 'Season 3']
		]);
		await pickSource('TVmaze');
		await waitFor(() => expect(fetchSeasons).toHaveBeenLastCalledWith('job_1', 'tvmaze'));
	});

	it('falls back to a number input when the season list fails', async () => {
		vi.mocked(fetchSeasons).mockRejectedValueOnce(new Error('HTTP 502'));
		vi.mocked(matchIdentity).mockResolvedValue(tvmazePreview);
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await pickSource('TMDb');
		await waitFor(() => expect(screen.getByLabelText('Season')).toHaveAttribute('type', 'number'));
		await fireEvent.input(screen.getByLabelText('Season'), { target: { value: '4' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Preview again' }));
		expect(matchIdentity).toHaveBeenLastCalledWith('job_1', { source: 'tmdb', season: 4, apply: false });
	});

	it('shows the held season as a fact and a picked source previews on it', async () => {
		// The alternative's total comes from its own coverage (2 / 0.5), not the 6 rows.
		const id = held({ alternatives: [{ season: 3, coverage: 0.5, matches: 2 }] });
		id.tracks = id.tracks!.map((t) => ({
			...t,
			proposals: { 'placement:episode_runtime:tmdb': { season: 7, episode: 1 } }
		}));
		fetchIdentity.mockResolvedValue(id);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ episodes_unsure: true }), tracks, matching: false } });
		const fit = await screen.findByTestId('season-fit');
		expect(fit).toHaveTextContent('Season 7, 6 of 6 titles');
		expect(fit).toHaveTextContent('Also fits Season 3 (2 of 4 titles)');
		expect(screen.queryByRole('button', { name: /Season 7/ })).toBeNull();
		vi.mocked(matchIdentity).mockResolvedValueOnce(tvmazePreview);
		await pickSource('TVmaze');
		expect(matchIdentity).toHaveBeenCalledWith('job_1', { source: 'tvmaze', season: 7, apply: false });
		await rerunSeasonOption('Season 7');
		expect((screen.getByLabelText('Season') as HTMLSelectElement).value).toBe('7');
	});

	it('a picked source without a held season previews on the first other fit', async () => {
		fetchIdentity.mockResolvedValue(held({ alternatives: [{ season: 3, coverage: 1, matches: 6 }] }));
		vi.mocked(matchIdentity).mockResolvedValueOnce(tvmazePreview);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ episodes_unsure: true }), tracks, matching: false } });
		expect(await screen.findByTestId('season-fit')).toHaveTextContent('Also fits Season 3 (6 of 6 titles)');
		await pickSource('TVmaze');
		expect(matchIdentity).toHaveBeenCalledWith('job_1', { source: 'tvmaze', season: 3, apply: false });
		await rerunSeasonOption('Season 3');
		expect((screen.getByLabelText('Season') as HTMLSelectElement).value).toBe('3');
	});

	it('explains a held result in one line, the rest behind the (i)', async () => {
		const id = held({ extra: { hold_reasons: ['ambiguous', 'nominal_runtimes'] } });
		id.tracks = id.tracks!.map((t) => ({
			...t,
			proposals: { 'placement:episode_runtime:tmdb': { season: 2, episode: 1 } }
		}));
		fetchIdentity.mockResolvedValue(id);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ episodes_unsure: true }), tracks, matching: false } });
		expect(
			await screen.findByText('Season 2 is a guess: the titles fit equally well one episode earlier or later.')
		).toBeInTheDocument();
		expect(screen.queryByText(/rounded runtimes/)).toBeNull();
		expect(screen.queryByText(/Nothing is applied until/)).toBeNull();
		expect(screen.queryByText(/in Info/)).toBeNull();
		const why = screen.getByRole('button', { name: 'Why this is a guess' });
		expect(why.closest('.alert')).toHaveClass('alert-warning');
		expect(why.closest('.alert')?.querySelector('svg')).toHaveAttribute('data-icon', 'warning');
		expect(why).toHaveAttribute('aria-expanded', 'false');
		await fireEvent.click(why);
		expect(screen.getByText('The source lists rounded runtimes, not real ones.')).toBeInTheDocument();
	});

	it('has no (i) when there is a single reason', async () => {
		fetchIdentity.mockResolvedValue(held({ extra: { hold_reasons: ['near_tie'] } }));
		renderComponent(EpisodeMatchPanel, { props: { job: job({ episodes_unsure: true }), tracks, matching: false } });
		expect(await screen.findByText('This match is a guess: another season fits about as well.')).toBeInTheDocument();
		expect(screen.queryByRole('button', { name: 'Why this is a guess' })).toBeNull();
	});

	it('tells its owner when a hand pick saved', async () => {
		const onchanged = vi.fn();
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false, onchanged } });
		const picker = await editPlacement('t05');
		await fireEvent.change(picker, { target: { value: 'extra' } });
		await waitFor(() => expect(onchanged).toHaveBeenCalledTimes(1));
	});
});

describe('EpisodeMatchPanel per-row season', () => {
	// Earlier blocks leave their list mocks in place; start each test from an empty list.
	beforeEach(() => {
		vi.mocked(fetchEpisodes).mockResolvedValue({
			source_id: 'placement:episode_runtime:tmdb',
			show_id: '5084',
			season: 1,
			episodes: []
		});
		vi.mocked(fetchSeasons).mockResolvedValue({
			source_id: 'placement:episode_runtime:tmdb',
			show_id: '5084',
			seasons: [1, 2, 3]
		});
	});
	// A row's season select.
	async function seasonOf(ref: string): Promise<HTMLSelectElement> {
		return (await screen.findByLabelText(`Season for ${ref}`)) as HTMLSelectElement;
	}
	// Wait for the per-row season list to load, so a season is selectable.
	const seasonListed = async (ref: string, n: number) =>
		within(await seasonOf(ref)).findByRole('option', { name: `Season ${n}` });
	const fiveSeasons = () =>
		vi.mocked(fetchSeasons).mockResolvedValue({
			source_id: 'placement:episode_runtime:tmdb',
			show_id: '5084',
			seasons: [1, 2, 3, 4, 5]
		});

	it('gives each row a season control seeded from the job', async () => {
		fetchIdentity.mockResolvedValue(unplaced);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 4 }), tracks, matching: false } });
		await seasonOf('t00');
		await seasonListed('t00', 1);
		for (const t of tracks) expect((await seasonOf(t.source_ref)).value).toBe('4');
		expect([...(await seasonOf('t00')).options].map((o) => o.text)).toEqual([
			'-',
			'Specials',
			'Season 1',
			'Season 2',
			'Season 3',
			'Season 4'
		]);
		expect(fetchSeasons).toHaveBeenCalledWith('job_1', 'tmdb');
	});

	it('shows a saved season over the job season', async () => {
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 4 }), tracks, matching: false } });
		await seasonOf('t00');
		expect((await seasonOf('t00')).value).toBe('1');
	});

	it('with no season anywhere, reads "-", fetches no list and still offers the roles', async () => {
		fetchIdentity.mockResolvedValue(unplaced);
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await seasonOf('t00');
		expect((await seasonOf('t00')).value).toBe('');
		expect((await seasonOf('t00')).selectedOptions[0].text).toBe('-');
		const select = screen.getByLabelText('Set placement for t00') as HTMLSelectElement;
		expect(select).toBeEnabled();
		expect([...select.options].map((o) => o.value)).toEqual(['', ...EXTRA_ROLES]);
		await fireEvent.change(select, { target: { value: 'extra' } });
		expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_0', { role: 'extra' });
		expect(fetchEpisodes).not.toHaveBeenCalled();
	});

	it('changing a row season reloads only that row episodes', async () => {
		fetchIdentity.mockResolvedValue(unplaced);
		fiveSeasons();
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 4 }), tracks, matching: false } });
		await seasonOf('t02');
		await seasonListed('t02', 5);
		await waitFor(() => expect(fetchEpisodes).toHaveBeenCalledWith('job_1', 'tmdb', 4));
		await fireEvent.change(await seasonOf('t02'), { target: { value: '5' } });
		await waitFor(() => expect(fetchEpisodes).toHaveBeenCalledWith('job_1', 'tmdb', 5));
		expect(vi.mocked(fetchEpisodes).mock.calls.filter((c) => c[2] === 5)).toHaveLength(1);
		expect(fetchEpisodes).toHaveBeenCalledTimes(2);
		expect((await seasonOf('t02')).value).toBe('5');
		for (const ref of ['t00', 't01', 't03', 't04', 't05']) expect((await seasonOf(ref)).value).toBe('4');
		expect(updateTrack).not.toHaveBeenCalled();
	});

	it('saves season and episode together from the picker', async () => {
		fetchIdentity.mockResolvedValue(unplaced);
		vi.mocked(fetchEpisodes).mockImplementation((_job, _src, season) =>
			Promise.resolve({
				source_id: 'placement:episode_runtime:tmdb',
				show_id: '5084',
				season,
				episodes: [{ number: 2, name: `S${season} Two`, runtime_s: 3000 }]
			})
		);
		fiveSeasons();
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 4 }), tracks, matching: false } });
		await seasonOf('t02');
		await seasonListed('t02', 5);
		await fireEvent.change(await seasonOf('t02'), { target: { value: '5' } });
		const select = screen.getByLabelText('Set placement for t02') as HTMLSelectElement;
		await waitFor(() => expect([...select.options].map((o) => o.text)).toContain('E02 S5 Two, 50m'));
		await fireEvent.change(select, { target: { value: 's5e2' } });
		expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_2', {
			role: 'episode',
			season: 5,
			episode_number: 2,
			episode_name: 'S5 Two'
		});
		// Saved: the picked season is dropped, so the row shows what the reload
		// says (this mock still has none, so the job's).
		await waitFor(async () => expect((await seasonOf('t02')).value).toBe('4'));
	});

	it('changing the season of a placed row saves nothing and loads that season', async () => {
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		await seasonOf('t01');
		await seasonListed('t01', 2);
		await fireEvent.change(await seasonOf('t01'), { target: { value: '2' } });
		await waitFor(() => expect(fetchEpisodes).toHaveBeenCalledWith('job_1', 'tmdb', 2));
		expect((await seasonOf('t01')).value).toBe('2');
		expect((await seasonOf('t00')).value).toBe('1');
		expect(updateTrack).not.toHaveBeenCalled();
	});

	it('drops a picked season after a revert', async () => {
		const id = structuredClone(applied);
		id.tracks![1].identity_provenance = { episode_number: 'manual' };
		fetchIdentity.mockResolvedValue(id);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		await seasonOf('t01');
		await seasonListed('t01', 2);
		await fireEvent.change(await seasonOf('t01'), { target: { value: '2' } });
		expect((await seasonOf('t01')).value).toBe('2');
		await fireEvent.click(screen.getByRole('button', { name: 'Revert' }));
		await waitFor(async () => expect((await seasonOf('t01')).value).toBe('1'));
	});

	it('marks the episodes other rows of that season already hold as used', async () => {
		vi.mocked(fetchEpisodes).mockResolvedValue({
			source_id: 'placement:episode_runtime:tmdb',
			show_id: '5084',
			season: 1,
			episodes: [
				{ number: 1, name: 'Ep 1', runtime_s: 3093 },
				{ number: 2, name: 'Ep 2', runtime_s: 3093 }
			]
		});
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		const select = (await editPlacement('t00')) as HTMLSelectElement;
		await waitFor(() => expect(select.options.length).toBeGreaterThan(1));
		expect([...select.options].slice(1, 3).map((o) => o.text)).toEqual(['E01 Ep 1, 52m', 'E02 Ep 2, 52m (used)']);
	});

	it('offers Fill the rest after a hand pick and previews only', async () => {
		const id = structuredClone(unplaced);
		Object.assign(id.tracks![0], {
			role: 'episode',
			season: 1,
			episode_number: 3,
			episode_name: 'Ep 3',
			identity_provenance: { episode_number: 'manual' }
		});
		fetchIdentity.mockResolvedValue(id);
		vi.mocked(matchIdentity).mockResolvedValueOnce(
			previewOver(id, [
				{
					source_id: 'placement:episode_runtime:tmdb',
					matches: [{ source_ref: 't01', season: 1, episode: 4, episode_name: 'Ep 4', confidence: 0.8 }]
				}
			])
		);
		renderComponent(EpisodeMatchPanel, {
			props: { job: job({ season: 1, disc_number: 2 }), tracks, matching: false }
		});
		await fireEvent.click(await screen.findByRole('button', { name: 'Fill the rest' }));
		expect(matchIdentity).toHaveBeenCalledWith('job_1', {
			source: 'tmdb',
			season: 1,
			disc_number: 2,
			apply: false
		});
		expect(await screen.findByRole('button', { name: 'Pin and apply TMDb' })).toBeInTheDocument();
		expect(screen.getByText('TMDb proposes')).toBeInTheDocument();
		expect(await sourceButton('TMDb')).toHaveAttribute('aria-pressed', 'true');
	});

	it('offers Fill the rest on a fully auto-placed disc once a row is set by hand', async () => {
		const id = structuredClone(applied);
		id.tracks![1].identity_provenance = { episode_number: 'manual' };
		fetchIdentity.mockResolvedValue(id);
		vi.mocked(matchIdentity).mockResolvedValueOnce(tvmazePreview);
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await fireEvent.click(await screen.findByRole('button', { name: 'Fill the rest' }));
		// No job season: the hand-set row's saved season is the one sent.
		expect(matchIdentity).toHaveBeenCalledWith('job_1', { source: 'tmdb', season: 1, apply: false });
		expect(vi.mocked(matchIdentity).mock.calls[0][1]).not.toHaveProperty('scan_seasons');
	});

	it('Fill the rest sends no season when the hand-set rows disagree and the job has none', async () => {
		const id = structuredClone(applied);
		id.tracks![1].identity_provenance = { episode_number: 'manual' };
		Object.assign(id.tracks![2], { season: 2, identity_provenance: { episode_number: 'manual' } });
		fetchIdentity.mockResolvedValue(id);
		vi.mocked(matchIdentity).mockResolvedValueOnce(tvmazePreview);
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await fireEvent.click(await screen.findByRole('button', { name: 'Fill the rest' }));
		expect(matchIdentity).toHaveBeenCalledWith('job_1', { source: 'tmdb', apply: false });
		const sent = vi.mocked(matchIdentity).mock.calls[0][1];
		expect(sent).not.toHaveProperty('season');
		expect(sent).not.toHaveProperty('scan_seasons');
	});

	it("the picked source's season seeds the rows that have none", async () => {
		fetchIdentity.mockResolvedValue(unplaced);
		// The preview never lands, so the rows stay editable.
		vi.mocked(matchIdentity).mockReturnValue(new Promise(() => {}));
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		await seasonOf('t00');
		expect((await seasonOf('t00')).value).toBe('');
		await pickSource('TMDb');
		await pickSeason('2');
		await waitFor(async () => expect((await seasonOf('t00')).value).toBe('2'));
		await waitFor(() => expect(fetchEpisodes).toHaveBeenCalledWith('job_1', 'tmdb', 2));
		// Scan names no season: the rows fall back to the job's (none).
		await pickSeason('scan');
		await waitFor(async () => expect((await seasonOf('t00')).value).toBe(''));
	});

	it('offers no Fill the rest without a hand pick', async () => {
		fetchIdentity.mockResolvedValue(unplaced);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		await seasonOf('t00');
		expect(screen.queryByRole('button', { name: 'Fill the rest' })).toBeNull();
	});
});

describe('EpisodeMatchPanel source switcher', () => {
	// TheDiscDB placed the disc; TMDb's stored result is there too.
	const discMapped: IdentityView = {
		...applied,
		sources: { 'placement:disc_map': { status: 'ok' }, 'placement:episode_runtime:tmdb': { status: 'ok' } },
		tracks: applied.tracks!.map((t, i) => ({
			...t,
			identity_provenance: (i === 5 ? {} : { episode_number: 'placement:disc_map' }) as Record<string, string>,
			proposals: {
				...t.proposals,
				...(i === 5 ? {} : { 'placement:disc_map': { season: 1, episode: i + 1 } })
			}
		}))
	};
	const discMapPreview: MatchPreview = previewOver(discMapped, [
		{
			source_id: 'placement:disc_map',
			matches: [0, 1, 2, 3, 4].map((i) => ({ source_ref: `t0${i}`, season: 1, episode: i + 1 }))
		}
	]);

	it('previews the disc map as stored, with no options, and pins it on apply', async () => {
		const id = structuredClone(discMapped);
		id.pin = { episode: 'placement:episode_runtime:tmdb' };
		fetchIdentity.mockResolvedValue(id);
		vi.mocked(matchIdentity).mockResolvedValueOnce(discMapPreview).mockResolvedValueOnce({ outcomes: [] });
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1, disc_number: 2 }), tracks, matching: false } });
		expect(await sourceButton('TheDiscDB')).toHaveTextContent('rank 1, 5 of 6 exact');
		await pickSource('TheDiscDB');
		expect(matchIdentity).toHaveBeenCalledWith('job_1', { source: 'thediscdb', apply: false });
		expect(await screen.findByText(/0 tracks change if you apply TheDiscDB/)).toBeInTheDocument();
		expect(screen.queryByLabelText('Season')).toBeNull();
		expect(screen.queryByLabelText('Tolerance (s)')).toBeNull();
		expect(screen.queryByRole('button', { name: 'Preview again' })).toBeNull();
		expect(screen.getByRole('columnheader', { name: 'TheDiscDB proposes' })).toBeInTheDocument();
		await fireEvent.click(screen.getByRole('button', { name: 'Pin and apply TheDiscDB' }));
		expect(matchIdentity).toHaveBeenLastCalledWith('job_1', { source: 'thediscdb', apply: true });
		await waitFor(() => expect(screen.queryByText(/if you apply TheDiscDB/)).toBeNull());
	});

	it('offers no disc map preview when the disc map has no entry', async () => {
		fetchIdentity.mockResolvedValue({
			...applied,
			sources: { ...applied.sources, 'placement:disc_map': { status: 'miss' } }
		});
		renderComponent(EpisodeMatchPanel, { props: { job: job(), tracks, matching: false } });
		const disc = await sourceButton('TheDiscDB');
		expect(disc).toHaveTextContent('No entry for this disc');
		expect(disc).toBeDisabled();
	});

	it('pins an episode source over the disc map, naming it in the bar', async () => {
		fetchIdentity.mockResolvedValue(discMapped);
		vi.mocked(matchIdentity).mockResolvedValueOnce(tvmazePreview);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		await pickSource('TVmaze');
		expect(
			await screen.findByText('Applying pins TVmaze for this job: it outranks TheDiscDB and your settings order here.')
		).toBeInTheDocument();
	});

	it('counts the hand-set tracks the apply keeps', async () => {
		const id = structuredClone(applied);
		id.tracks![0].identity_provenance = { episode_number: 'manual' };
		fetchIdentity.mockResolvedValue(id);
		vi.mocked(matchIdentity).mockResolvedValueOnce(tvmazePreview);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		await pickSource('TVmaze');
		// t00 is the one TVmaze moves, but it is set by hand: nothing changes and it is kept.
		expect(
			await screen.findByText(
				'0 tracks change if you apply TVmaze. 1 track you set by hand is kept. Nothing is saved yet.'
			)
		).toBeInTheDocument();
		expect(screen.getByText('kept, set by you')).toBeInTheDocument();
	});

	it('shows the output names the preview gives', async () => {
		vi.mocked(fetchNamingPreview).mockResolvedValue({
			routed: true,
			session_name: 'TV',
			job_output_dir: '',
			job_output_name: '',
			items: [{ track_id: 'trk_0', output_path: 'TV/Show/Show - s01e01.mkv', output_dir: 'TV/Show', output_name: 'x' }]
		});
		vi.mocked(matchIdentity).mockResolvedValueOnce({
			...tvmazePreview,
			names: { trk_0: 'TV/Show/Show - s01e02.mkv', trk_1: 'TV/Show/Show - s01e02.mkv' }
		});
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		await pickSource('TVmaze');
		expect(await screen.findByRole('columnheader', { name: 'Output name after apply' })).toBeInTheDocument();
		const renamed = await screen.findAllByText('Show - s01e02');
		expect(renamed[0]).toHaveAttribute('data-renamed', 'true');
	});

	it('Discard drops the preview and the options', async () => {
		vi.mocked(matchIdentity).mockResolvedValueOnce(tvmazePreview);
		renderComponent(EpisodeMatchPanel, { props: { job: job({ season: 1 }), tracks, matching: false } });
		await pickSource('TVmaze');
		await screen.findByText(/1 track changes/);
		await fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
		expect(screen.queryByRole('button', { name: 'Preview again' })).toBeNull();
		expect(matchIdentity).toHaveBeenCalledTimes(1);
		expect(await sourceButton('TVmaze')).toHaveAttribute('aria-pressed', 'false');
		expect(screen.getByRole('columnheader', { name: 'Placement' })).toBeInTheDocument();
	});
});
