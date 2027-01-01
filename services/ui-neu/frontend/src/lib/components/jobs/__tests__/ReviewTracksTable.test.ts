// Open arms the coverage tool reports that are Svelte's, not the component's: each text `{...}`
// compiles to `(...) ?? ''`, and none of these is null where it renders (among them a row's
// `Angle {row.angle}` chip and a version set's `{summary}` row).
import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent, waitFor, within } from '$lib/testing/render';
import { updateTrack, searchMetadata } from '$lib/api/jobs';
import ReviewTracksTable from '../ReviewTracksTable.svelte';
import type { TrackView } from '$lib/types/api.gen';
import { createJob } from '../../../__fixtures__/job';
import { bladeRunnerTracks } from '../../../__fixtures__/version-sets';

vi.mock('$lib/stores/auth', async () => {
	const { readable } = await import('svelte/store');
	return { isAdmin: readable(true), isAuthenticated: readable(true), authStore: readable({ role: 'admin' }) };
});

vi.mock('$lib/api/jobs', () => ({
	fetchMatchDetails: vi.fn(() => Promise.resolve({ candidates: [] })),
	updateTrack: vi.fn(() => Promise.resolve({})),
	patchJob: vi.fn(() => Promise.resolve({})),
	clearTrackTitle: vi.fn(),
	searchMetadata: vi.fn(),
	fetchMediaDetail: vi.fn()
}));

const track = (o: Partial<TrackView>): TrackView =>
	({ id: 'trk_0', index: 0, source_ref: '0', kind: 'video_title', duration_seconds: null, ...o }) as TrackView;

afterEach(cleanup);

describe('ReviewTracksTable', () => {
	it('keeps a click on the category select from opening the title search', async () => {
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'movie' }),
				tracks: [track({ id: 'trk_3', index: 3, category: 'extra' })],
				isVideo: true,
				isTv: false,
				isMusic: false
			}
		});
		await fireEvent.click(screen.getByRole('combobox', { name: 'Category for track 3' }));
		expect(screen.queryByText('Search')).toBeNull();
	});

	it.each(['disc_backup', 'data_dump'] as const)(
		'offers no category on the %s row of a video disc, even to an admin',
		(kind) => {
			renderComponent(ReviewTracksTable, {
				props: {
					job: createJob({ media_type: 'movie' }),
					tracks: [track({ id: 'trk_3', index: 3, kind, category: 'main' })],
					isVideo: true,
					isTv: false,
					isMusic: false
				}
			});
			expect(screen.queryByRole('combobox', { name: /Category/ })).toBeNull();
		}
	);

	it('offers no category on a disc that is not video, even to an admin', () => {
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'music' }),
				tracks: [track({ id: 'trk_3', index: 3, kind: 'audio_track', category: 'extra' })],
				isVideo: false,
				isTv: false,
				isMusic: true
			}
		});
		expect(screen.queryByRole('combobox', { name: /Category/ })).toBeNull();
	});

	it('lets an admin set a title category and sends the role edit', async () => {
		const onrefresh = vi.fn();
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'movie' }),
				tracks: [track({ id: 'trk_3', index: 3, category: 'extra', duration_seconds: 300 })],
				isVideo: true,
				isTv: false,
				isMusic: false,
				onrefresh
			}
		});
		const select = screen.getByRole('combobox', { name: 'Category for track 3' });
		expect(select).toHaveValue('auto');
		await fireEvent.change(select, { target: { value: 'trailer' } });
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith(expect.any(String), 'trk_3', { role: 'trailer' }));
		await waitFor(() => expect(onrefresh).toHaveBeenCalled());
	});

	it('shows the scan estimate as the length before the rip', () => {
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'tv' }),
				tracks: [track({ expected_duration_seconds: 3093 })],
				isVideo: true,
				isTv: true,
				isMusic: false
			}
		});
		expect(screen.getByText('51m 33s')).toBeInTheDocument();
		expect(screen.queryByText('--')).toBeNull();
	});

	it('labels an extra instead of showing it as unplaced', () => {
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'tv' }),
				tracks: [
					track({
						id: 'trk_0',
						index: 0,
						source_ref: '0',
						role: 'episode',
						episode_number: 1,
						episode_name: 'The Ripper',
						duration_seconds: 3093
					}),
					track({ id: 'trk_5', index: 5, source_ref: '5', role: 'extra', duration_seconds: 542 }),
					track({ id: 'trk_6', index: 6, source_ref: '6', duration_seconds: 2990 })
				],
				isVideo: true,
				isTv: true,
				isMusic: false
			}
		});
		expect(screen.getByTestId('track-role')).toHaveTextContent('Extra');
		// Every track has an Include box, like the job page.
		expect(screen.getAllByRole('checkbox', { name: /Include track/ })).toHaveLength(3);
		// The placed episode shows its name beside the number, as on the job page.
		expect(screen.getByTestId('track-episode-name')).toHaveTextContent('The Ripper');
		// The episode and the unplaced title keep their number box.
		expect(screen.getAllByPlaceholderText('--')).toHaveLength(2);
	});

	it('shows the generated name as the episode once a session names the track', () => {
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'tv' }),
				tracks: [track({ id: 'trk_0', role: 'episode', episode_number: 1, episode_name: 'The Ripper' })],
				fileNames: new Map([['trk_0', 'Kolchak - S01E01 - The Ripper.mkv']]),
				isVideo: true,
				isTv: true,
				isMusic: false
			}
		});
		expect(screen.getByTestId('track-generated-name')).toHaveTextContent('Kolchak - S01E01 - The Ripper.mkv');
		expect(screen.queryByPlaceholderText('--')).toBeNull();
	});

	it('the Include box leaves a track out of the output', async () => {
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'tv' }),
				tracks: [track({ id: 'trk_0' })],
				isVideo: true,
				isTv: true,
				isMusic: false
			}
		});
		const box = screen.getByRole('checkbox', { name: 'Include track 0' });
		expect(box).toBeChecked();
		await fireEvent.click(box);
		expect(updateTrack).toHaveBeenCalledWith(expect.anything(), 'trk_0', { excluded: true });
	});

	// The search box is also labelled Title; the edit field has no aria-label.
	const editTitle = () => screen.getAllByLabelText('Title').find((el) => !el.hasAttribute('aria-label')) as HTMLElement;

	it('keeps a typed title and edition in the open editor when the tracks reload', async () => {
		vi.mocked(searchMetadata).mockResolvedValue({
			candidates: [{ title: 'Picked', year: 2024, kind: 'movie', poster_url: null, provider_id: 'tt1111' }]
		});
		const job = createJob({ media_type: 'movie' });
		const tracks = [track({ id: 'trk_0', title: 'Feature', edition: 'Extended' })];
		const { rerender } = renderComponent(ReviewTracksTable, {
			props: { job, tracks, isVideo: true, isMusic: false }
		});
		await fireEvent.click(screen.getByTitle('Search title'));
		await fireEvent.input(screen.getByRole('textbox', { name: 'Title' }), { target: { value: 'query' } });
		await fireEvent.click(screen.getByText('Search'));
		await fireEvent.click(await screen.findByRole('button', { name: 'Edit before using' }));
		await fireEvent.input(editTitle(), { target: { value: 'Typed Title' } });
		await fireEvent.input(screen.getByLabelText('Edition'), { target: { value: 'Typed Cut' } });
		// The dashboard card reloads the job detail on each job event: new track objects.
		await rerender({ job, tracks: tracks.map((t) => ({ ...t })), isVideo: true, isMusic: false });
		expect(editTitle()).toHaveValue('Typed Title');
		expect(screen.getByLabelText('Edition')).toHaveValue('Typed Cut');
	});

	describe('rip copy', () => {
		const GB = 1024 ** 3;
		const four = (o: Partial<TrackView> = {}) =>
			[0, 1, 2, 3].map((i) =>
				track({ id: `trk_${i}`, index: i, source_ref: `${i}`, expected_size_bytes: 10 * GB, excluded: i > 1, ...o })
			);
		const render = (jobOverrides: Parameters<typeof createJob>[0], tracks: TrackView[]) =>
			renderComponent(ReviewTracksTable, {
				props: { job: createJob(jobOverrides), tracks, isVideo: true, isMusic: false }
			});

		it('says a per-title tick rips and transcodes the title', () => {
			render({ status: 'awaiting_review', rip_method: 'per_title' }, four());
			const box = screen.getByRole('checkbox', { name: 'Include track 0' });
			expect(box).toHaveAttribute('title', 'Rip and transcode this title');
			expect(box).toBeEnabled();
		});

		it('says an mkv all tick only includes the title in the transcode', () => {
			render({ status: 'awaiting_review', rip_method: 'mkv_all' }, four());
			expect(screen.getByRole('checkbox', { name: 'Include track 0' })).toHaveAttribute(
				'title',
				'Include this title in the transcode'
			);
		});

		it('disables the box of a title that was not ripped', () => {
			render({ status: 'ripped', rip_invocation: 'per_title' }, four({ status: 'skipped' }));
			const box = screen.getByRole('checkbox', { name: 'Include track 3' });
			expect(box).toBeDisabled();
			expect(box).not.toBeChecked();
			expect(box).toHaveAttribute('title', 'Not ripped: unticked before a per-title rip reached it, or cancelled');
		});

		it('shows the size column and the per-title totals line', () => {
			render({ status: 'awaiting_review', rip_method: 'per_title' }, four());
			expect(screen.getByRole('columnheader', { name: 'Size' })).toBeInTheDocument();
			expect(screen.getAllByText('~10 GB')).toHaveLength(4);
			expect(screen.getByTestId('rip-plan-line')).toHaveTextContent('Rips 2 of 4 titles, about 20 GB');
		});

		it('shows the mkv all totals line, and the transcode count after Start', () => {
			const { unmount } = renderComponent(ReviewTracksTable, {
				props: {
					job: createJob({ status: 'awaiting_review', rip_method: 'mkv_all' }),
					tracks: four(),
					isVideo: true,
					isMusic: false
				}
			});
			expect(screen.getByTestId('rip-plan-line')).toHaveTextContent('Rips all 4 titles, about 40 GB. 2 transcode.');
			unmount();
			render({ status: 'ripping', rip_invocation: 'mkv_all' }, four());
			expect(screen.getByTestId('rip-plan-line')).toHaveTextContent('2 of 4 titles transcode');
		});

		it('has no totals line and a plain Include state for scanned titles and non-admins', () => {
			renderComponent(ReviewTracksTable, {
				props: {
					job: createJob({ status: 'awaiting_review' }),
					tracks: [],
					scanTitles: [{ index: 0, duration_seconds: 60, size_bytes: 2048 }],
					isVideo: true,
					isMusic: false
				}
			});
			expect(screen.queryByTestId('rip-plan-line')).toBeNull();
			expect(screen.getByText('~2 KB')).toBeInTheDocument();
			expect(screen.queryByRole('checkbox')).toBeNull();
		});
	});
});

describe('ReviewTracksTable, a disc with versions of the film', () => {
	const movie = (tracks: TrackView[]) =>
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'movie', status: 'awaiting_review' }),
				tracks,
				isVideo: true,
				isTv: false,
				isMusic: false
			}
		});

	it('gives every movie row its own label, and the unrippable ones the MakeMKV label', () => {
		movie(bladeRunnerTracks());
		const rows = screen.getAllByRole('row');
		const withText = (text: string) => rows.find((r) => r.textContent?.includes(text));
		// 00095: a primary MakeMKV does not list, filed as the film
		const first = withText('00095.mpls')!;
		expect(first).toHaveTextContent('Main feature');
		expect(first).toHaveTextContent("MakeMKV can't rip this");
		expect(first.querySelector('input[type="checkbox"]')).toBeDisabled();
		// 00102: a primary the backend files as an extra
		expect(withText('00102.mpls')).toHaveTextContent('Extra');
		expect(withText('00102.mpls')!.querySelector('input[type="checkbox"]')).not.toBeDisabled();
		// the longer cut is an edition; its copy and decoy are labelled by their class
		expect(withText('00103.mpls')).toHaveTextContent('Copy of #2');
		expect(withText('00500.mpls')).toHaveTextContent('Decoy playlist of #3');
		expect(withText('00400.mpls')).toHaveTextContent('Edition');
	});

	it('folds the versions of the film into one row that names the one kept', () => {
		movie(bladeRunnerTracks());
		expect(screen.getByRole('button', { name: /6 versions of the film: keeping #3$/ })).toHaveAttribute(
			'aria-expanded',
			'false'
		);
		expect(screen.queryByText('00342.mpls')).toBeNull();
	});

	it('expands the set to the choice, where the two angles differ by their ref', async () => {
		movie(bladeRunnerTracks());
		await fireEvent.click(screen.getByRole('button', { name: /versions of the film/ }));
		expect(screen.getByTestId('version-set-choice')).toBeInTheDocument();
		expect(screen.getByRole('radio', { name: /Angle 1/ })).toBeChecked();
		expect(screen.getByRole('radio', { name: /Angle 2/ })).not.toBeChecked();
		expect(screen.getByText('00334.mpls:2')).toBeInTheDocument();
		await fireEvent.click(screen.getByRole('button', { name: /versions of the film/ }));
		expect(screen.queryByTestId('version-set-choice')).toBeNull();
	});

	it('shows the angle on an angle row whose pick is not listed', () => {
		const tracks = bladeRunnerTracks().filter((t) => t.source_ref === '00334.mpls:2');
		tracks[0].title_class = 'primary';
		tracks[0].title_class_ref = null;
		movie(tracks);
		expect(screen.getByTestId('track-angle')).toHaveTextContent('Angle 2');
		expect(screen.getByText('00334.mpls:2')).toBeInTheDocument();
		expect(screen.getByTestId('track-3d')).toBeInTheDocument();
	});

	it('names an edition row by the name the job gives that version of the film', () => {
		movie(bladeRunnerTracks().map((t) => (t.source_ref === '00400.mpls' ? { ...t, version_name: 'Extended' } : t)));
		const row = screen.getAllByRole('row').find((r) => r.textContent?.includes('00400.mpls'))!;
		expect(within(row).getByTestId('track-feature-label')).toHaveTextContent('Extended');
	});

	it("labels a title by the backend's category, which the category select shows as Auto", () => {
		movie([
			track({ id: 'a', index: 1, source_ref: '00001.mpls', expected_duration_seconds: 2400, category: 'main' }),
			track({ id: 'b', index: 2, source_ref: '00002.mpls', expected_duration_seconds: 5400, category: 'featurette' })
		]);
		const [film, featurette] = screen.getAllByTestId('track-feature-label');
		expect(film).toHaveTextContent('Main feature');
		expect(featurette).toHaveTextContent('Featurette');
		expect(screen.getAllByRole('option', { name: 'Auto (Main feature)' })).toHaveLength(1);
	});

	it('leaves a copy and a decoy of the film to their class labels', () => {
		const film = { expected_duration_seconds: 7200, category: 'main' as const };
		movie([
			track({ id: 'a', index: 0, source_ref: '00800.mpls', title_class: 'primary', ...film }),
			track({
				id: 'b',
				index: 1,
				source_ref: '00801.mpls',
				title_class: 'duplicate',
				title_class_ref: '00800.mpls',
				excluded: true,
				...film
			}),
			track({
				id: 'c',
				index: 2,
				source_ref: '00802.mpls',
				title_class: 'decoy',
				title_class_ref: '00800.mpls',
				excluded: true,
				...film
			})
		]);
		expect(screen.getAllByRole('row').filter((r) => r.textContent?.includes('.mpls'))).toHaveLength(3);
		expect(screen.getAllByTestId('track-feature-label')).toHaveLength(1);
	});

	it('gives the tracks of a music CD no feature label', () => {
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'music', disc_type: 'cd' }),
				tracks: [track({ id: 'a', index: 1, source_ref: '1', kind: 'audio_track', category: 'extra' })],
				isVideo: false,
				isTv: false,
				isMusic: true
			}
		});
		expect(screen.queryByTestId('track-feature-label')).toBeNull();
	});

	it('keeps each episode of a TV disc on its own row when the disc holds it twice', () => {
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'tv', status: 'awaiting_review' }),
				tracks: [
					track({ id: 'a', index: 0, source_ref: '00001.mpls', title_class: 'primary', category: 'episode' }),
					track({
						id: 'b',
						index: 1,
						source_ref: '00002.mpls',
						title_class: 'variant',
						title_class_ref: '00001.mpls',
						category: 'episode',
						excluded: true
					})
				],
				isVideo: true,
				isTv: true,
				isMusic: false
			}
		});
		expect(screen.queryByRole('button', { name: /versions of the film/ })).toBeNull();
		expect(screen.getAllByPlaceholderText('--')).toHaveLength(2);
	});

	it('labels a TV disc by its episodes, not as a feature', () => {
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'tv' }),
				tracks: [
					track({
						id: 'a',
						index: 1,
						source_ref: '1',
						expected_duration_seconds: 9000,
						title_class: 'primary',
						category: 'episode'
					})
				],
				isVideo: true,
				isTv: true,
				isMusic: false
			}
		});
		expect(screen.queryByTestId('track-feature-label')).toBeNull();
	});
});
