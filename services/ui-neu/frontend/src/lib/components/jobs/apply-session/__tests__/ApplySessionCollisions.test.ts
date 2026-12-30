import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup } from '$lib/testing/render';
import ApplySessionCollisions from '../ApplySessionCollisions.svelte';
import type { CollisionCause, CollisionInfo, CollisionJob } from '$lib/types/api.gen';
import { formatShortDateTime } from '$lib/utils/format';

const JOB_ID = 'job-applying-0001';
const OTHER_JOB_ID = 'job-someone-else-12345678';

function collision(over: Partial<CollisionInfo> = {}): CollisionInfo {
	return {
		output_path: '/out/a.mkv',
		existing_task_id: null,
		on_filesystem: false,
		reason: 'existing_task',
		existing_job_id: null,
		...over
	};
}

const TRACKS = [
	{ id: 'trk_a', index: 1 },
	{ id: 'trk_b', index: 2 }
];
const MANUAL: CollisionCause = {
	field: 'custom_filename',
	source: 'manual',
	value: 'Show Disc 1',
	template_has_track_token: true,
	cleared_example: 'TV/Show/Season 01/Show - S01E01 - Pilot.mkv'
};
const PLACED: CollisionCause = { field: 'placement', source: 'manual', value: 'S01E01' };
const TEMPLATE: CollisionCause = { field: 'template', value: 'Show - Disc.mkv', template_has_track_token: false };

function dup(cause: CollisionCause, over: Partial<CollisionInfo> = {}): CollisionInfo {
	return collision({
		output_path: 'TV/Show/Season 01/Show Disc 1.mkv',
		reason: 'duplicate_in_request',
		track_ids: ['trk_a', 'trk_b'],
		cause,
		...over
	});
}

function renderView(collisions: CollisionInfo[], over: Record<string, unknown> = {}) {
	const onclose = vi.fn();
	const onoverwrite = vi.fn();
	const onreplace = vi.fn();
	renderComponent(ApplySessionCollisions, {
		props: { collisions, jobId: JOB_ID, submitting: false, onclose, onoverwrite, onreplace, ...over }
	});
	return { onclose, onoverwrite, onreplace };
}

const RIPPED = '2026-12-12T20:00:00Z';

function heldBy(over: Partial<CollisionJob> = {}, path = '/out/a.mkv'): CollisionInfo {
	return collision({
		output_path: path,
		existing_task_id: 'txt_1',
		on_filesystem: true,
		existing_job_id: 'job_earlier',
		existing_job: {
			id: 'job_earlier',
			title: 'Kolchak S1D1',
			ripped_at: RIPPED,
			same_disc: true,
			earlier_rip_of_this_disc: true,
			finished: true,
			replaceable: true,
			...over
		}
	});
}

afterEach(() => {
	cleanup();
});

describe('ApplySessionCollisions', () => {
	it('renders one row per collision with its path in a code element', () => {
		renderView([collision({ output_path: '/out/a.mkv' }), collision({ output_path: '/out/b.mkv' })]);
		expect(screen.getByText('/out/a.mkv').tagName).toBe('CODE');
		expect(screen.getByText('/out/b.mkv').tagName).toBe('CODE');
		expect(screen.getAllByRole('listitem')).toHaveLength(2);
	});

	it.each([
		['existing_task', '(queued/done in DB)'],
		['on_disk', '(exists on disk)']
	] as const)('labels a %s collision', (reason, text) => {
		renderView([collision({ reason })]);
		expect(screen.getByText(text)).toBeTruthy();
	});

	it('labels a path the applying job holds without naming a job', () => {
		renderView([collision({ existing_job_id: JOB_ID })]);
		expect(screen.getByText('(queued/done in DB)')).toBeTruthy();
	});

	it('labels a path another job holds, recorded without that job, with no job id', () => {
		renderView([collision({ existing_job_id: OTHER_JOB_ID })]);
		expect(screen.getByText('(queued/done in DB)')).toBeTruthy();
		expect(screen.queryByText(/in job/)).toBeNull();
	});

	it('shows the cross-job notice without Overwrite, even beside a duplicate', () => {
		renderView([collision({ reason: 'duplicate_in_request' }), collision({ existing_job_id: OTHER_JOB_ID })]);
		expect(screen.getByTestId('cross-job-collision-notice')).toBeTruthy();
		expect(screen.queryByTestId('apply-session-overwrite')).toBeNull();
		expect(screen.queryByText(/won't help here/)).toBeNull();
	});

	it('explains a duplicate on its own, without Overwrite', () => {
		renderView([collision({ reason: 'duplicate_in_request' })]);
		expect(screen.getByTestId('duplicate-collision')).toBeTruthy();
		expect(screen.queryByText("This session can't be applied because of path collisions:")).toBeNull();
		expect(screen.queryByRole('list')).toBeNull();
		expect(screen.queryByTestId('cross-job-collision-notice')).toBeNull();
		expect(screen.queryByTestId('apply-session-overwrite')).toBeNull();
	});

	it('shows the confirm note with Overwrite otherwise', () => {
		renderView([collision({ existing_job_id: JOB_ID })]);
		expect(screen.getByText(/to queue anyway/)).toBeTruthy();
		expect(screen.queryByTestId('cross-job-collision-notice')).toBeNull();
		expect(screen.getByTestId('apply-session-overwrite').textContent?.trim()).toBe('Overwrite');
	});

	it('disables Overwrite and reads Applying... while submitting', () => {
		renderView([collision()], { submitting: true });
		const btn = screen.getByTestId('apply-session-overwrite') as HTMLButtonElement;
		expect(btn.disabled).toBe(true);
		expect(btn.textContent?.trim()).toBe('Applying...');
	});

	it('calls onclose from Cancel and onoverwrite from Overwrite', async () => {
		const { onclose, onoverwrite } = renderView([collision()]);
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
		expect(onclose).toHaveBeenCalledTimes(1);
		await fireEvent.click(screen.getByTestId('apply-session-overwrite'));
		expect(onoverwrite).toHaveBeenCalledTimes(1);
	});

	describe('a path another job made', () => {
		it('an earlier rip of this disc: names it, links it, and offers Replace instead of Overwrite', async () => {
			const { onreplace } = renderView([heldBy(), heldBy({}, '/out/b.mkv')]);
			expect(screen.getAllByText('(made by Kolchak S1D1)')).toHaveLength(2);
			expect(screen.getAllByText('(file on disk)')).toHaveLength(2);
			expect(screen.getByRole('link', { name: 'Kolchak S1D1' })).toHaveAttribute('href', '/jobs/job_earlier');
			expect(screen.getByTestId('holding-job')).toHaveTextContent(
				`Kolchak S1D1 (ripped ${formatShortDateTime(RIPPED)}) already made these files.`
			);
			expect(screen.queryByTestId('cross-job-collision-notice')).toBeNull();
			expect(screen.queryByTestId('apply-session-overwrite')).toBeNull();
			const replace = screen.getByTestId('apply-session-replace');
			expect(replace).toHaveTextContent("Replace the earlier rip's output");
			await fireEvent.click(replace);
			expect(onreplace).toHaveBeenCalledWith(['job_earlier']);
		});

		it('an earlier rip still transcoding: says so, with no Replace', () => {
			renderView([heldBy({ finished: false, transcoding: true, replaceable: false })]);
			expect(screen.getByTestId('holding-job')).toHaveTextContent(
				"holds these paths: it is still transcoding. Change this session's template, or remove that job, then apply the session again."
			);
			expect(screen.queryByTestId('apply-session-replace')).toBeNull();
			expect(screen.queryByTestId('apply-session-overwrite')).toBeNull();
		});

		it('a job that does not match this disc: says so, with no Replace', () => {
			renderView([heldBy({ same_disc: false, earlier_rip_of_this_disc: false, replaceable: false })]);
			expect(screen.getByTestId('holding-job')).toHaveTextContent("holds these paths: it doesn't match this disc.");
			expect(screen.queryByTestId('apply-session-replace')).toBeNull();
		});

		it('parked before the rip: no Replace yet, the note says the job page offers it', () => {
			renderView([heldBy()], { parked: true });
			expect(screen.queryByTestId('apply-session-replace')).toBeNull();
			expect(screen.getByTestId('cross-job-collision-notice')).toHaveTextContent(
				"When the rip finishes, the session is held and the job page offers to replace the earlier rip's output."
			);
		});

		it('disables Replace and reads Applying... while submitting', () => {
			renderView([heldBy()], { submitting: true });
			const btn = screen.getByTestId('apply-session-replace') as HTMLButtonElement;
			expect(btn.disabled).toBe(true);
			expect(btn.textContent?.trim()).toBe('Applying...');
		});
	});

	describe('tracks that share a path', () => {
		it('a manual override: the path once, its tracks, the Why, the cleared name and both fixes', () => {
			renderView([dup(MANUAL)], { tracks: TRACKS, onclearoverrides: vi.fn(), onopenepisodes: vi.fn() });
			expect(screen.getByText('2 tracks would be written to one file, so nothing was queued.')).toBeTruthy();
			expect(screen.getAllByText('TV/Show/Season 01/Show Disc 1.mkv')).toHaveLength(1);
			expect(screen.getByTestId('duplicate-collision-tracks')).toHaveTextContent('Tracks Track 1, Track 2');
			expect(screen.getByTestId('duplicate-collision-why')).toHaveTextContent(
				'Why Each has the filename override "Show Disc 1", set by you. An override replaces the whole name the template builds.'
			);
			expect(screen.getByText('Show - S01E01 - Pilot.mkv').tagName).toBe('CODE');
			expect(screen.getByText(/Clearing the overrides gives names like/)).toBeTruthy();
			expect(screen.getByText(/Overwrite is not offered: it can't separate 2 files\./)).toBeTruthy();
			expect(screen.queryByTestId('duplicate-collision-advice')).toBeNull();
			expect(screen.getByTestId('apply-session-open-episodes')).toHaveTextContent('Open episode screen');
			expect(screen.getByTestId('apply-session-clear-overrides')).toHaveTextContent('Clear overrides and apply');
			expect(screen.queryByTestId('apply-session-overwrite')).toBeNull();
		});

		it('Clear overrides and apply hands over the tracks to revert', async () => {
			const onclearoverrides = vi.fn();
			renderView([dup(MANUAL)], { onclearoverrides });
			await fireEvent.click(screen.getByTestId('apply-session-clear-overrides'));
			expect(onclearoverrides).toHaveBeenCalledWith(['trk_a', 'trk_b']);
		});

		it('Clear overrides and apply is disabled and reads Applying... while submitting', () => {
			renderView([dup(MANUAL)], { onclearoverrides: vi.fn(), submitting: true });
			const btn = screen.getByTestId('apply-session-clear-overrides') as HTMLButtonElement;
			expect(btn.disabled).toBe(true);
			expect(btn).toHaveTextContent('Applying...');
		});

		it('Open episode screen calls its handler', async () => {
			const onopenepisodes = vi.fn();
			renderView([dup(MANUAL)], { onopenepisodes });
			await fireEvent.click(screen.getByTestId('apply-session-open-episodes'));
			expect(onopenepisodes).toHaveBeenCalledTimes(1);
		});

		it('offers neither fix where the host has no handler for it', () => {
			renderView([dup(MANUAL)]);
			expect(screen.queryByTestId('apply-session-open-episodes')).toBeNull();
			expect(screen.queryByTestId('apply-session-clear-overrides')).toBeNull();
		});

		it('an override another source set: the episode screen only', () => {
			renderView([dup({ ...MANUAL, source: 'placement:disc_map' })], {
				onclearoverrides: vi.fn(),
				onopenepisodes: vi.fn()
			});
			expect(screen.getByTestId('duplicate-collision-why')).toHaveTextContent(', from TheDiscDB.');
			expect(screen.getByTestId('apply-session-open-episodes')).toBeTruthy();
			expect(screen.queryByTestId('apply-session-clear-overrides')).toBeNull();
		});

		it('a shared placement: the Why and the episode screen, no {track} advice', () => {
			renderView([dup(PLACED)], { onclearoverrides: vi.fn(), onopenepisodes: vi.fn() });
			expect(screen.getByTestId('duplicate-collision-why')).toHaveTextContent(
				'Why Each is placed on S01E01, set by you, so the template gives them one name.'
			);
			expect(screen.queryByTestId('duplicate-collision-advice')).toBeNull();
			expect(screen.queryByText(/Clearing the overrides/)).toBeNull();
			expect(screen.getByTestId('apply-session-open-episodes')).toBeTruthy();
			expect(screen.queryByTestId('apply-session-clear-overrides')).toBeNull();
		});

		it('a template with no {track}: the advice, and no fix to offer', () => {
			renderView([dup(TEMPLATE)], { onclearoverrides: vi.fn(), onopenepisodes: vi.fn() });
			expect(screen.getByTestId('duplicate-collision-advice')).toHaveTextContent(
				'Pick a session whose template includes {track}, or rip with a single-track preset.'
			);
			expect(screen.queryByTestId('apply-session-open-episodes')).toBeNull();
			expect(screen.queryByTestId('apply-session-clear-overrides')).toBeNull();
			expect(screen.getByRole('button', { name: 'Cancel' })).toBeTruthy();
		});

		it('a template that has {track}: no advice', () => {
			renderView([dup({ ...TEMPLATE, template_has_track_token: true })]);
			expect(screen.queryByTestId('duplicate-collision-advice')).toBeNull();
		});

		it('names a track the list does not hold by its id', () => {
			renderView([dup(TEMPLATE)], { tracks: [TRACKS[0]] });
			expect(screen.getByTestId('duplicate-collision-tracks')).toHaveTextContent('Tracks Track 1, trk_b');
		});

		it('lists no tracks for a collision that names none', () => {
			renderView([dup(TEMPLATE, { track_ids: [] })]);
			expect(screen.queryByTestId('duplicate-collision-tracks')).toBeNull();
			expect(screen.getByText('Two or more tracks would be written to one file, so nothing was queued.')).toBeTruthy();
		});

		it('explains each shared path beside the list of the others', () => {
			renderView([
				dup(MANUAL),
				dup(PLACED, { output_path: 'TV/Show/Season 01/Show - S01E01.mkv' }),
				collision({ reason: 'on_disk', output_path: '/out/b.mkv' })
			]);
			expect(screen.getAllByTestId('duplicate-collision')).toHaveLength(2);
			expect(screen.getByText("This session can't be applied because of path collisions:")).toBeTruthy();
			expect(screen.getAllByRole('listitem')).toHaveLength(1);
			expect(screen.getByText('(exists on disk)')).toBeTruthy();
			expect(screen.queryByTestId('apply-session-overwrite')).toBeNull();
		});
	});

	describe('parked (applied before the rip)', () => {
		it('warns, and offers Apply and Apply and overwrite', async () => {
			const { onclose, onoverwrite } = renderView([collision({ reason: 'on_disk' })], { parked: true });
			expect(screen.getByText('Applied. When the rip finishes, its outputs would collide with:')).toBeTruthy();
			expect(screen.queryByRole('button', { name: 'Cancel' })).toBeNull();
			expect(screen.getByText(/Paths can still change before the rip ends/)).toBeTruthy();
			await fireEvent.click(screen.getByTestId('apply-session-keep'));
			expect(onclose).toHaveBeenCalledTimes(1);
			const overwrite = screen.getByTestId('apply-session-overwrite');
			expect(overwrite).toHaveTextContent('Apply and overwrite');
			await fireEvent.click(overwrite);
			expect(onoverwrite).toHaveBeenCalledTimes(1);
		});

		it('says the session will be held while another job holds an output', () => {
			renderView([collision({ existing_job_id: OTHER_JOB_ID })], { parked: true });
			expect(screen.getByTestId('cross-job-collision-notice')).toHaveTextContent(
				"Some outputs are owned by another job. The session is held when the rip finishes until that job's output is removed."
			);
			expect(screen.queryByTestId('apply-session-overwrite')).toBeNull();
			expect(screen.getByTestId('apply-session-keep')).toBeTruthy();
		});

		it('warns of a duplicate path with the same Why', () => {
			renderView([dup(TEMPLATE)], { parked: true, tracks: TRACKS });
			expect(screen.getByText('When the rip finishes, 2 tracks would be written to one file.')).toBeTruthy();
			expect(screen.getByTestId('duplicate-collision-why')).toHaveTextContent(
				'Why The session template names every track "Show - Disc.mkv": it has no per-track token.'
			);
			expect(screen.getByTestId('apply-session-keep')).toBeTruthy();
			expect(screen.queryByTestId('apply-session-overwrite')).toBeNull();
		});

		it('names the in-flight overwrite', () => {
			renderView([collision({ reason: 'on_disk' })], { parked: true, submitting: true });
			expect(screen.getByTestId('apply-session-overwrite')).toHaveTextContent('Applying...');
		});
	});
});
