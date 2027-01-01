// The review card's Episodes section renders the same rows as the job page, with their rip states.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, within } from '$lib/testing/render';
import DiscReviewWidget from '../DiscReviewWidget.svelte';
import type { IdentityView, JobView, TrackStatus } from '$lib/types/api.gen';
import { plan, createJob, createJobDetail, createTrack } from '../../../__fixtures__/job';

vi.mock('$lib/stores/auth', async () => {
	const { derived, writable } = await import('svelte/store');
	const _role = writable<string | null>('admin');
	return { role: { subscribe: _role.subscribe }, isAdmin: derived(_role, (r) => r === 'admin') };
});
vi.mock('$lib/api/jobs', () => ({
	fetchJob: vi.fn(),
	setJobMediaType: vi.fn(() => Promise.resolve({})),
	resolveJob: vi.fn(() => Promise.resolve({})),
	fetchNamingPreview: vi.fn(() => Promise.resolve({ items: [] })),
	updateTrack: vi.fn(() => Promise.resolve({}))
}));
vi.mock('$lib/api/identity', () => ({
	fetchIdentity: vi.fn(),
	matchIdentity: vi.fn(() => new Promise(() => {})),
	unpinIdentity: vi.fn(() => new Promise(() => {})),
	fetchEpisodes: vi.fn(() => new Promise(() => {})),
	fetchSeasons: vi.fn(() => new Promise(() => {}))
}));
vi.mock('$lib/api/sessions', () => ({ fetchSessions: vi.fn(() => Promise.resolve([])) }));
type RipperListener = (jobIds: Set<string>, eventTypes: Map<string, Set<string>>) => void;
const ripperListeners: RipperListener[] = [];
function fireRipperEvent(jobId: string, eventType: string) {
	ripperListeners.forEach((fn) => fn(new Set([jobId]), new Map([[jobId, new Set([eventType])]])));
}
vi.mock('$lib/stores/ripper-events.svelte', () => ({
	startRipperEvents: vi.fn(),
	onRipperEvent: (fn: RipperListener) => {
		ripperListeners.push(fn);
		return () => ripperListeners.splice(ripperListeners.indexOf(fn), 1);
	}
}));
vi.mock('$lib/api/ws', () => ({
	wsClient: { subscribe: vi.fn(() => vi.fn()), start: vi.fn(), stop: vi.fn() }
}));

import { fetchJob } from '$lib/api/jobs';
import { fetchIdentity } from '$lib/api/identity';
import { wsClient } from '$lib/api/ws';

const TMDB = 'placement:episode_runtime:tmdb';
let n = 0;
let JOB = '';
let ids: [string, string] = ['', ''];
beforeEach(() => {
	n += 1;
	JOB = `job_card_${n}`;
	ids = [`trk_card_${n}_a`, `trk_card_${n}_b`];
	vi.mocked(wsClient.subscribe).mockClear();
	vi.mocked(fetchIdentity).mockResolvedValue({
		sources: { [TMDB]: { status: 'ok' } },
		pin: {},
		tracks: ids.map((id, i) => ({
			track_id: id,
			source_ref: `t0${i}`,
			role: 'episode',
			season: 1,
			episode_number: i + 1,
			episode_name: `Ep ${i + 1}`,
			identity_provenance: { episode_number: TMDB },
			proposals: {}
		}))
	} as IdentityView);
});
afterEach(() => {
	cleanup();
	vi.clearAllMocks();
});

const TV = (o: Partial<JobView> = {}): Partial<JobView> => ({
	id: JOB,
	title: 'Kolchak',
	status: 'awaiting_review',
	disc_type: 'bluray',
	media_type: 'tv',
	has_series: true,
	rip_method: 'auto',
	rip_invocation: null,
	rip_plan: plan('per_title'),
	...o
});

async function openRows(job: Partial<JobView>, statuses: [TrackStatus, TrackStatus], excluded: [boolean, boolean]) {
	const tracks = ids.map((id, i) =>
		createTrack({
			id,
			job_id: JOB,
			source_ref: `t0${i}`,
			index: i,
			status: statuses[i],
			excluded: excluded[i],
			attempts: 1,
			duration_seconds: 3000
		})
	);
	vi.mocked(fetchJob).mockResolvedValue({ ...createJobDetail({ tracks }), job: createJob(job) });
	renderComponent(DiscReviewWidget, { props: { job: createJob(job) } });
	await fireEvent.click(await screen.findByRole('button', { name: 'Episodes' }));
	const panel = await screen.findByTestId('episode-panel');
	await within(panel).findByText('t01', { selector: 'td' });
	return { panel, tracks };
}
const rowOf = (panel: HTMLElement, ref: string) => within(panel).getByText(ref, { selector: 'td' }).closest('tr')!;

describe('DiscReviewWidget episode rows by rip state', () => {
	it('says an unticked row is skipped at Start and not transcoded before a single-titles rip', async () => {
		const { panel } = await openRows(TV(), ['queued', 'queued'], [false, true]);
		const unticked = within(rowOf(panel, 't01'));
		expect(unticked.getByText('skipped at Start')).toBeInTheDocument();
		expect(unticked.getByText('Not transcoded')).toBeInTheDocument();
		expect(unticked.getByRole('checkbox', { name: 'Include t01' })).toBeEnabled();
		expect(within(rowOf(panel, 't00')).queryByText('skipped at Start')).toBeNull();
	});

	it('says an unticked row still rips before a full-disc rip', async () => {
		const fullDisc = TV({ rip_method: 'mkv_all', rip_plan: plan('mkv_all', { method: 'mkv_all' }) });
		const { panel } = await openRows(fullDisc, ['queued', 'queued'], [false, true]);
		expect(within(rowOf(panel, 't01')).getByText('rips, not transcoded')).toBeInTheDocument();
	});

	it('says an unticked row still rips when the ticked titles are enough of the disc for auto to rip it all', async () => {
		const { panel } = await openRows(TV({ rip_plan: plan('mkv_all') }), ['queued', 'queued'], [false, true]);
		expect(within(rowOf(panel, 't01')).getByText('rips, not transcoded')).toBeInTheDocument();
		expect(screen.getByTestId('rip-row')).toHaveTextContent('Full disc');
	});

	it('does not follow the rip feed of a disc waiting for review', async () => {
		await openRows(TV(), ['queued', 'queued'], [false, false]);
		expect(vi.mocked(wsClient.subscribe).mock.calls.map(([t]) => t)).not.toContain(`ripper.progress.${JOB}`);
	});

	// The dashboard takes a disc off the review card once its rip starts; a card handed a ripping job
	// still passes the live percent through to the rows.
	it('passes the live rip percent through to the rows, and clears it when the title stops ripping', async () => {
		const ripping = TV({ status: 'ripping', rip_invocation: 'per_title' });
		const { panel, tracks } = await openRows(ripping, ['in_progress', 'queued'], [false, false]);
		const emit = (payload: Record<string, unknown>) => {
			const call = vi.mocked(wsClient.subscribe).mock.calls.find(([t]) => t === `ripper.progress.${JOB}`);
			(call?.[1] as (env: { payload: Record<string, unknown> }) => void)({ payload });
		};
		emit({ progress_pct: 5, track_id: ids[0], track_pct: 42, track_attempts: 1 });
		expect(await within(rowOf(panel, 't00')).findByText('ripping 42%')).toBeInTheDocument();
		emit({ progress_pct: 9, track_id: ids[0], track_pct: 64, track_attempts: 1 });
		expect(await within(rowOf(panel, 't00')).findByText('ripping 64%')).toBeInTheDocument();

		const done = [{ ...tracks[0], status: 'done' as const }, tracks[1]];
		vi.mocked(fetchJob).mockResolvedValue({ ...createJobDetail({ tracks: done }), job: createJob(ripping) });
		fireRipperEvent(JOB, 'rip.identify_resolved');
		await vi.waitFor(() => expect(within(rowOf(panel, 't00')).queryByText(/ripping/)).toBeNull());
	});
});
