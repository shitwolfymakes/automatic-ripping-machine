// One shared output path as the apply dialog and the parked notes show it.
// The branches left uncovered in DuplicateCollision.svelte are the `?? ''` arms Svelte compiles around each
// template interpolation; they cannot run, since every interpolated value here is a string.
import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import DuplicateCollision from '../DuplicateCollision.svelte';
import type { CollisionCause, CollisionInfo } from '$lib/types/api.gen';

afterEach(cleanup);

const TRACKS = [
	{ id: 'trk_a', index: 1 },
	{ id: 'trk_b', index: 2 }
];

const shared = (cause: CollisionCause | null, over: Partial<CollisionInfo> = {}): CollisionInfo => ({
	output_path: 'TV/Show/Season 01/Show - S01E02 - Two.mkv',
	existing_task_id: null,
	on_filesystem: false,
	reason: 'duplicate_in_request',
	track_ids: ['trk_a', 'trk_b'],
	cause,
	...over
});

const text = (testId: string) => screen.getByTestId(testId).textContent?.replace(/\s+/g, ' ').trim();

describe('DuplicateCollision', () => {
	it('shows the path once, its tracks and why they share it', () => {
		const cause: CollisionCause = {
			field: 'override_and_template',
			source: 'manual',
			value: 'Show - S01E02 - Two.mkv'
		};
		renderComponent(DuplicateCollision, { collision: shared(cause), tracks: TRACKS });
		expect(screen.getByText('TV/Show/Season 01/Show - S01E02 - Two.mkv')).toBeInTheDocument();
		expect(text('duplicate-collision-tracks')).toBe('Tracks Track 1, Track 2');
		expect(text('duplicate-collision-why')).toBe(
			'Why A filename override names some of them "Show - S01E02 - Two.mkv", set by you, and the template gives the rest that name.'
		);
		expect(screen.queryByTestId('duplicate-collision-advice')).toBeNull();
		expect(screen.getByTestId('duplicate-collision')).toHaveTextContent(
			'2 tracks would be written to one file, so nothing was queued.'
		);
		expect(screen.getByTestId('duplicate-collision')).not.toHaveTextContent('Clearing the overrides');
	});

	it('gives the {track} advice for a template that names the tracks alike', () => {
		const cause: CollisionCause = { field: 'template', value: 'Show - Disc.mkv', template_has_track_token: false };
		renderComponent(DuplicateCollision, { collision: shared(cause), tracks: TRACKS });
		expect(text('duplicate-collision-advice')).toBe(
			'Pick a session whose template includes {track}, or rip with a single-track preset.'
		);
	});

	it('names the cleared file for overrides clearing would free', () => {
		const cause: CollisionCause = {
			field: 'custom_filename',
			source: 'manual',
			value: 'Show Disc 1',
			template_has_track_token: true,
			cleared_example: 'TV/Show/Season 01/Show - S01E01 - Pilot.mkv'
		};
		renderComponent(DuplicateCollision, { collision: shared(cause), tracks: TRACKS });
		expect(screen.getByTestId('duplicate-collision')).toHaveTextContent(
			'Clearing the overrides gives names like Show - S01E01 - Pilot.mkv.'
		);
	});

	it('a parked collision with no cause or tracks recorded keeps the headline and the path', () => {
		renderComponent(DuplicateCollision, {
			collision: shared(null, { track_ids: undefined }),
			parked: true,
			tracks: TRACKS
		});
		expect(screen.getByTestId('duplicate-collision')).toHaveTextContent(
			'When the rip finishes, two or more tracks would be written to one file.'
		);
		expect(screen.queryByTestId('duplicate-collision-tracks')).toBeNull();
		expect(screen.queryByTestId('duplicate-collision-why')).toBeNull();
	});

	it('shows an id the job no longer holds as itself', () => {
		renderComponent(DuplicateCollision, { collision: shared(null), tracks: [TRACKS[0]] });
		expect(text('duplicate-collision-tracks')).toBe('Tracks Track 1, trk_b');
	});
});
