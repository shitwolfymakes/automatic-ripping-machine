// Open arms the coverage tool reports that are Svelte's, not the component's: each text `{...}`
// compiles to `(...) ?? ''`, and none of these is null where it renders (among them a row's
// `Angle {row.angle}` chip).
import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent, waitFor, within } from '$lib/testing/render';
import { updateTrack, searchMetadata } from '$lib/api/jobs';
import ReviewTracksTable from '../ReviewTracksTable.svelte';
import type { JobView, TrackView } from '$lib/types/api.gen';
import { createJob, plan, createTrack } from '../../../__fixtures__/job';
import { bladeRunnerTracks } from '../../../__fixtures__/version-sets';
import { johnWickTracks } from '$lib/__fixtures__/john-wick';
import { groupTitles, titleSummary } from '$lib/jobs/title-groups';
import { avatarDisc1Tracks } from '$lib/__fixtures__/avatar-ce-disc1';
import { summaryLine } from '$lib/jobs/title-class';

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
	it("keeps the card's tables unstacked and framed", () => {
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'movie' }),
				tracks: [track({ id: 'trk_3', index: 3, category: 'extra' })],
				isVideo: true,
				isTv: false,
				isMusic: false
			}
		});
		expect(document.querySelector('.review-tracks-table-wrap')).not.toBeNull();
		expect(document.querySelector('table.responsive-table')).toBeNull();
	});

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

	it('gives a TV row its 3D chip and, to an admin, a category select that refreshes on save', async () => {
		const onrefresh = vi.fn();
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'tv' }),
				tracks: [
					track({ id: 'trk_0', stereo_3d: true }),
					track({ id: 'trk_1', index: 1, source_ref: '1', unrippable: true })
				],
				isVideo: true,
				isTv: true,
				isMusic: false,
				onrefresh
			}
		});
		expect(screen.getByTestId('track-3d')).toHaveTextContent('3D');
		const select = screen.getByRole('combobox', { name: 'Category for track 0' });
		await fireEvent.change(select, { target: { value: 'trailer' } });
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith(expect.any(String), 'trk_0', { role: 'trailer' }));
		await waitFor(() => expect(onrefresh).toHaveBeenCalled());
		// A title MakeMKV cannot rip keeps its box, titled with why it is off.
		expect(screen.getByRole('checkbox', { name: 'Include track 1' })).toHaveAttribute('title', "Not in MakeMKV's list");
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

	it("puts a series' save error above the titles-pending line", async () => {
		vi.mocked(updateTrack).mockRejectedValueOnce(new Error('denied'));
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'tv' }),
				tracks: [track({ id: 'trk_0', role: 'episode', episode_number: 1 })],
				isVideo: true,
				isTv: true,
				isMusic: false,
				titlesPending: true
			}
		});
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Include track 0' }));
		const error = await screen.findByText('Failed to update track: denied');
		const pending = screen.getByTestId('titles-pending');
		expect(error.compareDocumentPosition(pending) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
		expect(screen.getAllByTestId('titles-pending')).toHaveLength(1);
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
			render({ status: 'awaiting_review', rip_plan: plan('per_title') }, four());
			const box = screen.getByRole('checkbox', { name: 'Include track 0' });
			expect(box).toHaveAttribute('title', 'Rip and transcode this title');
			expect(box).toBeEnabled();
		});

		it('says an mkv all tick only includes the title in the transcode', () => {
			render({ status: 'awaiting_review', rip_plan: plan('mkv_all') }, four());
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

		it('shows the size column in every group it draws, and no group left empty', async () => {
			render({ status: 'awaiting_review', rip_method: 'per_title' }, four());
			const drawn = groupTitles(four()).filter((g) => g.total > 0).length;
			expect(screen.queryByRole('button', { name: /Not content/ })).toBeNull();
			expect(screen.getAllByRole('columnheader', { name: 'Size' })).toHaveLength(drawn);
			expect(screen.getAllByText('~10 GB')).toHaveLength(4);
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

	it('gives the unrippable rows the MakeMKV label and no box, and an extra its category', () => {
		movie(bladeRunnerTracks());
		const rows = screen.getAllByRole('row');
		const withText = (text: string) => rows.find((r) => r.textContent?.includes(text));
		// 00095: a primary MakeMKV does not list, filed as the film
		const first = withText('00095.mpls')!;
		expect(first).toHaveTextContent("Not in MakeMKV's list");
		expect(first).toHaveTextContent("Can't rip");
		expect(first.querySelector('input[type="checkbox"]')).toBeNull();
		// 00102: a short primary is an extra, ticked, with its category
		const extra = withText('00102.mpls')!;
		expect(within(extra).getByRole('combobox', { name: 'Category for track 2' })).toBeInTheDocument();
		expect(extra.querySelector('input[type="checkbox"]')).not.toBeDisabled();
		// the longer cut is an edition: it can be named in the Edition column, with no class chip
		expect(within(withText('00400.mpls')!).getByRole('textbox', { name: 'Edition name' })).toBeInTheDocument();
		expect(within(withText('00400.mpls')!).queryByTestId('track-class-label')).toBeNull();
	});

	it('lists the versions, the decoy and the copy as family lines, not rows', () => {
		movie(bladeRunnerTracks());
		const families = screen.getAllByTestId('title-family').map((f) => f.textContent?.replace(/\s+/g, ' ').trim());
		expect(families).toEqual([
			expect.stringContaining('5 other versions of the film'),
			expect.stringContaining('1 decoy playlist'),
			expect.stringContaining('1 copy')
		]);
		expect(screen.queryByText('00342.mpls')).toBeNull();
		expect(screen.queryByText('00500.mpls')).toBeNull();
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

	it('a version row shows its edition and no version or runtime chip', () => {
		movie(
			bladeRunnerTracks().map((t) =>
				t.source_ref === '00400.mpls' ? { ...t, edition: 'Theatrical cut', version_name: 'Edition (2h 41m 42s)' } : t
			)
		);
		const row = screen.getAllByRole('row').find((r) => r.textContent?.includes('00400.mpls'))!;
		expect(within(row).getByRole('textbox', { name: 'Edition name' })).toHaveValue('Theatrical cut');
		expect(within(row).queryByTestId('track-feature-label')).toBeNull();
		expect(row.textContent).not.toMatch(/Edition \(/);
	});

	it("labels a title by the backend's category, which the category select shows as Auto", () => {
		movie([
			track({ id: 'a', index: 1, source_ref: '00001.mpls', expected_duration_seconds: 2400, category: 'main' }),
			track({ id: 'b', index: 2, source_ref: '00002.mpls', expected_duration_seconds: 5400, category: 'featurette' })
		]);
		expect(screen.getAllByRole('option', { name: 'Auto (Main feature)' })).toHaveLength(1);
		expect(screen.getAllByRole('option', { name: 'Auto (Featurette)' })).toHaveLength(1);
		expect(
			within(screen.getByTestId('title-group-feature')).getByRole('combobox', { name: 'Category for track 1' })
		).toBeInTheDocument();
		expect(
			within(screen.getByTestId('title-group-extras')).getByRole('combobox', { name: 'Category for track 2' })
		).toBeInTheDocument();
	});

	it('gives a copy and a decoy of the film no category of their own', () => {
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
		// The film keeps the one row with a category; its copy and decoy fold under it with none.
		expect(screen.getAllByRole('combobox', { name: /Category/ })).toHaveLength(1);
		expect(screen.getAllByRole('row').filter((r) => r.textContent?.includes('.mpls'))).toHaveLength(1);
		expect(screen.getByTestId('title-family')).toHaveAttribute('data-kind', 'left-out');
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

describe('ReviewTracksTable, a movie in three groups', () => {
	const job = createJob({ media_type: 'movie', title: 'John Wick', year: 2014, status: 'awaiting_review' });
	const show = () =>
		renderComponent(ReviewTracksTable, {
			props: { job, tracks: johnWickTracks(), isVideo: true, isTv: false, isMusic: false }
		});

	it('summary line matches titleSummary', () => {
		show();
		const expected = summaryLine(titleSummary(groupTitles(johnWickTracks())), {}).join(' | ');
		expect(screen.getByTestId('title-summary')).toHaveTextContent(expected);
		expect(screen.getByTestId('title-summary')).toHaveTextContent('314 titles on the disc | 10 to rip, about 44.1 GB');
	});

	describe('the rip mode on a film that is most of its disc', () => {
		const GB = 1024 ** 3;
		const film = createTrack({ id: 'f', index: 16, category: 'main', expected_size_bytes: 33.3 * GB });
		const extras = [3, 4].map((index) =>
			createTrack({ id: `x${index}`, index, category: 'extra', excluded: true, expected_size_bytes: 5 * GB })
		);
		const showPlan = (rip_plan: JobView['rip_plan']) =>
			renderComponent(ReviewTracksTable, {
				props: { job: { ...job, rip_plan }, tracks: [film, ...extras], isVideo: true, isTv: false, isMusic: false }
			});
		const headings = () =>
			screen.getAllByRole('heading', { level: 4 }).map((h) => h.textContent?.replace(/\s+/g, ' ').trim());

		it('says every title rips and the ticks pick the transcode', () => {
			showPlan(plan('mkv_all', { titles: 3, size_bytes: 43.3 * GB }));
			expect(screen.getByTestId('title-summary')).toHaveTextContent(
				'Full disc 3 titles on the disc | 3 to rip, about 43.3 GB | 1 to transcode'
			);
			expect(headings()).toEqual([
				'Feature 1 of 1 titles rip, 1 to transcode',
				'Extras 2 of 2 titles rip, 0 to transcode'
			]);
			expect(screen.getAllByRole('columnheader', { name: /Transcode/ })).toHaveLength(2);
			expect(screen.queryByRole('columnheader', { name: /Rip/ })).toBeNull();
			expect(screen.getByRole('checkbox', { name: 'Include track 3' })).toHaveAttribute(
				'title',
				'Include this title in the transcode'
			);
		});

		it('says only the ticked title rips', () => {
			showPlan(plan('per_title', { titles: 1, size_bytes: 33.3 * GB }));
			expect(screen.getByTestId('title-summary')).toHaveTextContent(
				'Single titles 3 titles on the disc | 1 to rip, about 33.3 GB'
			);
			expect(headings()).toEqual(['Feature 1 of 1 titles rip', 'Extras 0 of 2 titles rip']);
			expect(screen.getAllByRole('columnheader', { name: /Rip/ })).toHaveLength(2);
		});
	});

	it('on the dashboard, a disc whose extras are all film scenes shows one closed copies list and no Extras', () => {
		renderComponent(ReviewTracksTable, {
			props: { job, tracks: avatarDisc1Tracks(), isVideo: true, isTv: false, isMusic: false }
		});
		const families = screen.getAllByTestId('title-family');
		expect(families.map((f) => f.dataset.kind)).toEqual(['left-out']);
		expect(families[0]).toHaveTextContent('6 copies');
		expect(within(families[0]).getAllByRole('button')[0]).toHaveAttribute('aria-expanded', 'false');
		expect(screen.getAllByRole('heading', { level: 4 }).map((h) => h.textContent?.replace(/\s+/g, ' ').trim())).toEqual(
			['Feature 3 of 9 titles rip', 'Not content 0 of 11 titles rip']
		);
	});

	it('draws the Feature, Extras and Not content groups in that order, with no totals footer', () => {
		show();
		expect(screen.getAllByRole('heading', { level: 4 }).map((h) => h.textContent?.replace(/\s+/g, ' ').trim())).toEqual(
			['Feature 1 of 302 titles rip', 'Extras 9 of 10 titles rip', 'Not content 0 of 2 titles rip']
		);
		expect(screen.queryByTestId('rip-plan-line')).toBeNull();
	});

	describe('panel banners', () => {
		const PENDING =
			'Groups are ready from the disc structure. Start rip unlocks when MakeMKV finishes its own list, and titles it leaves out then lose their tick box.';
		const render = (ripMethod: JobView['rip_method'], titlesPending = false) =>
			renderComponent(ReviewTracksTable, {
				props: {
					job: { ...job, rip_method: ripMethod },
					tracks: johnWickTracks(),
					isVideo: true,
					isTv: false,
					isMusic: false,
					titlesPending
				}
			});
		const before = (a: Element, b: Element) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);

		it('says MakeMKV is still reading while its title list is pending', () => {
			render('per_title', true);
			const info = screen.getByTestId('titles-pending');
			expect(info).toHaveClass('alert', 'alert-info');
			expect(info.querySelector('svg')).toHaveAttribute('data-icon', 'info');
			expect(info).toHaveTextContent(PENDING);
			expect(before(screen.getByTestId('title-summary'), info)).toBe(true);
			expect(before(info, screen.getByTestId('title-group-feature'))).toBe(true);
		});

		it('drops the pending line once MakeMKV has its list', () => {
			render('per_title', false);
			expect(screen.queryByTestId('titles-pending')).toBeNull();
		});
	});
});
