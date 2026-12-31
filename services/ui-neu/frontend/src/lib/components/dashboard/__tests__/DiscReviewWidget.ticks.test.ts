import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor } from '$lib/testing/render';
import DiscReviewWidget from '../DiscReviewWidget.svelte';
import { createJob, createTrack } from '../../../__fixtures__/job';
import type { TrackView } from '$lib/types/api.gen';

vi.mock('$lib/stores/auth', async () => {
	const { derived, writable } = await import('svelte/store');
	const _role = writable<string | null>('admin');
	return { role: { subscribe: _role.subscribe }, isAdmin: derived(_role, (r) => r === 'admin') };
});

const server = vi.hoisted(() => ({ tracks: [] as TrackView[] }));

vi.mock('$lib/api/jobs', async () => {
	const { createJob, plan } = await import('../../../__fixtures__/job');
	// Auto rips the whole disc while at least half of it is ticked, as the backend plans it.
	const job = () => {
		const ticked = server.tracks.filter((t) => !t.excluded).length;
		const whole = ticked * 2 >= server.tracks.length;
		return createJob({
			status: 'awaiting_review',
			rip_plan: whole ? plan('mkv_all') : plan('per_title', { titles: ticked, size_bytes: ticked * 1e9 })
		});
	};
	return {
		fetchJob: vi.fn(() => Promise.resolve({ job: job(), tracks: server.tracks, fingerprints: [] })),
		fetchNamingPreview: vi.fn(() => Promise.resolve({ items: [] })),
		updateTrack: vi.fn((_id: string, trackId: string, data: { excluded?: boolean }) => {
			server.tracks = server.tracks.map((t) => (t.id === trackId ? { ...t, ...data } : t));
			return Promise.resolve(job());
		}),
		patchJob: vi.fn(() => Promise.resolve(job()))
	};
});
vi.mock('$lib/api/sessions', () => ({ fetchSessions: vi.fn(() => Promise.resolve([])) }));
vi.mock('$lib/api/iso', () => ({ cancelIsoRip: vi.fn() }));

function video(i: number, excluded: boolean) {
	return createTrack({
		id: `trk_${i}`,
		index: i,
		kind: 'video_title',
		source_ref: `0000${i}.mpls`,
		excluded,
		expected_size_bytes: 1_000_000_000
	});
}

describe('DiscReviewWidget tick counts', () => {
	afterEach(() => cleanup());

	it('follows the mode and the counts right after a title is unticked', async () => {
		server.tracks = [video(0, false), video(1, false), video(2, true), video(3, true)];
		renderComponent(DiscReviewWidget, {
			props: { job: createJob({ status: 'awaiting_review', rip_method: 'auto' }), paused: false }
		});
		await waitFor(() => expect(screen.getByTestId('rip-row')).toHaveTextContent('Full disc 4 titles, about 40 GB'));
		await fireEvent.click(screen.getByRole('button', { name: 'Titles' }));
		await waitFor(() => expect(screen.getByTestId('title-summary')).toHaveTextContent('2 to transcode'));
		expect(screen.getByTestId('title-summary')).toHaveTextContent('Full disc');

		await fireEvent.click(screen.getByRole('checkbox', { name: 'Include track 1' }));

		await waitFor(() =>
			expect(screen.getByTestId('rip-row')).toHaveTextContent('Single titles 1 of 4, about 953.7 MB')
		);
		expect(screen.getByTestId('title-summary')).toHaveTextContent('1 to rip, about 953.7 MB');
	});
});

describe('DiscReviewWidget rip method', () => {
	afterEach(() => cleanup());

	it('changing how the disc rips saves the method and reloads the card', async () => {
		const { patchJob, fetchJob } = await import('$lib/api/jobs');
		server.tracks = [video(0, false), video(1, false)];
		renderComponent(DiscReviewWidget, {
			props: { job: createJob({ status: 'awaiting_review', rip_method: 'auto' }), paused: false }
		});
		await fireEvent.click(await screen.findByRole('button', { name: 'Change how this disc rips' }));
		const loads = vi.mocked(fetchJob).mock.calls.length;
		await fireEvent.click(screen.getByRole('radio', { name: 'Single titles' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledWith('job_1', { rip_method: 'per_title' }));
		await waitFor(() => expect(vi.mocked(fetchJob).mock.calls.length).toBe(loads + 1));
	});
});
