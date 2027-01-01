// Open arms the coverage tool reports that are Svelte's, not the component's:
// each text or attribute `{...}` below compiles to `(...) ?? ''`, and each sits
// inside an #if on the same value. The track's year, the track's IMDb link, the attempt count (inside `attempts > 1`) and the failed
// track's last error. Also the track number in a song row's title editor
// label (`Track {track.index} title`), a number that is never nullish, and
// the song editor's value (`?.rawTitle ?? ''`), whose listing entry every song
// row rendered here has.
// And the class chip's tone and text (`{toneClass(label)}` and `{label.text}`),
// which are always strings.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderComponent, screen, cleanup, waitFor, fireEvent, within } from '$lib/testing/render';
import JobTrackRowHarness from './JobTrackRowHarness.svelte';
import { createJob, createTrack, plan } from '$lib/__fixtures__/job';
import type { JobView, NamingPreviewItem, TrackView } from '$lib/types/api.gen';
import { searchMetadata, updateTrack } from '$lib/api/jobs';
import { NOT_LISTED_LABEL, type TitleClassLabel } from '$lib/jobs/title-class';
import type { RowChip } from '$lib/jobs/review-rows';
import * as authStore from '$lib/stores/auth';
import { jobLive } from '$lib/stores/job-live.svelte';
import { measureAsCutOff } from '$lib/testing/cut-off';
import type { LiveSample } from '$lib/live/feeds';
import { createRawSnippet, type Snippet } from 'svelte';

vi.mock('$lib/stores/auth', async () => {
	const { derived, writable } = await import('svelte/store');
	const _role = writable<string | null>('admin');
	return {
		role: { subscribe: _role.subscribe },
		isAdmin: derived(_role, (r) => r === 'admin'),
		// Test-only helper - not part of the real module's public API.
		__setRole: (r: string | null) => _role.set(r)
	};
});

vi.mock('$lib/api/jobs', () => ({
	fetchMatchDetails: vi.fn(() => Promise.resolve({ candidates: [] })),
	searchMetadata: vi.fn(),
	fetchMediaDetail: vi.fn(),
	clearTrackTitle: vi.fn(),
	updateTrack: vi.fn()
}));

const ripTrack = vi.spyOn(jobLive, 'ripTrack');
const jobLiveGet = vi.spyOn(jobLive, 'get');
const sendsTrackFigures = vi.spyOn(jobLive, 'ripSendsTrackFigures');

const setRole = (authStore as unknown as { __setRole: (r: string | null) => void }).__setRole;

const onexcludedchange = vi.fn();
const ontitleapplied = vi.fn();
const onstageretried = vi.fn();
const ontrackedited = vi.fn();
const ontoggleedit = vi.fn();
const oncloseedit = vi.fn();

interface Overrides {
	job?: Partial<JobView>;
	tracksAreSeries?: boolean;
	preview?: NamingPreviewItem;
	editing?: boolean;
	excludeError?: string | null;
	musicTracks?: { number: number; title: string; rawTitle: string; durationLabel: string }[];
	canEditSongs?: boolean;
	onsongsave?: (index: number, raw: string) => Promise<void>;
	classLabel?: TitleClassLabel | null;
	chips?: RowChip[];
	nameable?: boolean;
	ontrackedited?: () => void | Promise<void>;
	phase?: 'review' | 'live';
	note?: Snippet;
	editionColumn?: boolean;
}

function renderRow(track: TrackView, overrides: Overrides = {}) {
	return renderComponent(JobTrackRowHarness, {
		job: createJob(overrides.job ?? {}),
		track,
		classLabel: overrides.classLabel ?? null,
		chips: overrides.chips,
		nameable: overrides.nameable,
		phase: overrides.phase ?? 'live',
		note: overrides.note,
		editionColumn: overrides.editionColumn,
		preview: overrides.preview,
		tracksAreSeries: overrides.tracksAreSeries ?? false,
		editing: overrides.editing ?? false,
		musicTracks: overrides.musicTracks,
		canEditSongs: overrides.canEditSongs,
		onsongsave: overrides.onsongsave,
		ontoggleedit,
		oncloseedit,
		onexcludedchange,
		excludeError: overrides.excludeError,
		ontitleapplied,
		onstageretried,
		ontrackedited: overrides.ontrackedited ?? ontrackedited
	});
}

function previewItem(trackId: string, outputName: string): NamingPreviewItem {
	return {
		track_id: trackId,
		track_number: 1,
		output_path: `Dir/${outputName}`,
		output_dir: 'Dir',
		output_name: outputName
	};
}

const text = (el: HTMLElement) => (el.textContent ?? '').replace(/\s+/g, ' ').trim();
const titleText = () => text(cell('Title'));
const row = () => document.querySelector<HTMLElement>('tr.table-row')!;
const cell = (label: string) => row().querySelector<HTMLElement>(`td[data-label="${label}"]`)!;

const pilot = () =>
	createTrack({
		id: 'trk_1',
		index: 1,
		kind: 'video_title',
		title: 'Pilot',
		year: 2008,
		imdb_id: 'tt0959621',
		edition: 'Extended',
		role: 'episode',
		category: 'episode',
		poster_url: 'https://example.test/p.jpg',
		episode_number: 1,
		episode_name: 'First',
		duration_seconds: 2750,
		size_bytes: 1_000_000_000,
		status: 'done',
		attempts: 2,
		custom_filename: 'my-pilot',
		transcode_status: 'in_progress',
		transcode_fps: 12.5,
		transcode_avg_fps: 10
	});

const failed = () =>
	createTrack({
		id: 'trk_2',
		index: 2,
		title: null,
		episode_number: 2,
		episode_name: null,
		duration_seconds: null,
		expected_duration_seconds: 600,
		excluded: true,
		status: 'failed',
		last_error: 'MakeMKV exited 1',
		attempts: 1
	});

const bare = () =>
	createTrack({
		id: 'trk_3',
		index: 3,
		title: null,
		episode_number: null,
		duration_seconds: null,
		expected_duration_seconds: null,
		role: 'episode',
		status: 'done'
	});

beforeEach(() => {
	setRole('admin');
	vi.clearAllMocks();
});

afterEach(() => {
	cleanup();
});

describe('JobTrackRow title class', () => {
	it('shows the class label in the meta pills, and none for a plain title', () => {
		renderRow(pilot(), { classLabel: { text: 'Copy of #0', tone: 'muted' } });
		expect(screen.getByTestId('track-class-label')).toHaveTextContent('Copy of #0');
		cleanup();
		renderRow(pilot());
		expect(screen.queryByTestId('track-class-label')).toBeNull();
	});

	it('shows the class label on a track that has no title of its own', () => {
		renderRow({ ...pilot(), title: null }, { classLabel: { text: 'Decoy playlist of #0', tone: 'muted' } });
		expect(screen.getByTestId('track-class-label')).toHaveTextContent('Decoy playlist of #0');
		cleanup();
		renderRow({ ...pilot(), title: null });
		expect(screen.queryByTestId('track-class-label')).toBeNull();
	});

	it('marks an informational label and leaves a muted one plain', () => {
		renderRow(pilot(), { classLabel: { text: 'Edition', tone: 'info' } });
		expect(screen.getByTestId('track-class-label')).toHaveClass('chip-info');
		cleanup();
		renderRow(pilot(), { classLabel: { text: 'Copy of #0', tone: 'muted' } });
		expect(screen.getByTestId('track-class-label')).not.toHaveClass('chip-info');
	});
});

describe('JobTrackRow', () => {
	it('marks an excluded track disabled and shows its index', () => {
		renderRow(failed());
		expect(row()).toHaveAttribute('data-disabled', 'true');
		expect(text(cell('#'))).toBe('2');
	});

	describe('the Title column', () => {
		it('shows a titled track with its poster, year, IMDb link, edition and category', () => {
			renderRow(pilot());
			const title = cell('Title');
			expect(text(title)).toContain('Pilot (2008)');
			expect(title.querySelector('img[data-poster]')).not.toBeNull();
			expect(within(title).getByRole('link', { name: 'IMDb' })).toHaveAttribute(
				'href',
				'https://www.imdb.com/title/tt0959621/'
			);
			expect(within(title).getByRole('textbox', { name: 'Edition name' })).toHaveValue('Extended');
		});

		it('lets an admin name a version of the film, and hides the edit from a title that is not one', async () => {
			renderRow({ ...pilot(), edition: null }, { nameable: true });
			expect(within(cell('Title')).getByRole('textbox', { name: 'Edition name' })).toBeInTheDocument();
			cleanup();
			renderRow({ ...pilot(), edition: null });
			expect(within(cell('Title')).queryByRole('textbox', { name: 'Edition name' })).toBeNull();
		});

		it('saves an edition name on an untitled track and tells the page', async () => {
			vi.mocked(updateTrack).mockResolvedValue({} as never);
			renderRow(createTrack({ id: 'trk_4', index: 4, title: null, edition: null }), { nameable: true });
			const input = within(cell('Title')).getByRole('textbox', { name: 'Edition name' });
			await fireEvent.input(input, { target: { value: 'Theatrical' } });
			await fireEvent.keyDown(input, { key: 'Enter' });
			await waitFor(() =>
				expect(updateTrack).toHaveBeenCalledWith(expect.any(String), 'trk_4', { edition: 'Theatrical' })
			);
			await waitFor(() => expect(ontrackedited).toHaveBeenCalled());
		});

		it('offers the revert of an edition the operator changed', () => {
			renderRow({ ...pilot(), identity_provenance: { edition: 'manual' } });
			expect(
				within(cell('Title')).getByRole('button', { name: "Revert to the disc's edition name" })
			).toBeInTheDocument();
			cleanup();
			renderRow(pilot());
			expect(within(cell('Title')).queryByRole('button', { name: "Revert to the disc's edition name" })).toBeNull();
		});

		it('keeps the row and its revert after Clear empties a hand-set edition on a plain title', () => {
			renderRow({ ...pilot(), edition: '', identity_provenance: { edition: 'manual' } });
			expect(within(cell('Title')).getByRole('textbox', { name: 'Edition name' })).toHaveValue('');
			expect(
				within(cell('Title')).getByRole('button', { name: "Revert to the disc's edition name" })
			).toBeInTheDocument();
			cleanup();
			renderRow({ ...pilot(), edition: '', identity_provenance: { edition: 'thediscdb' } });
			expect(within(cell('Title')).queryByTestId('track-edition')).toBeNull();
		});

		it('shows an edition name read-only to a non-admin, and no empty field', () => {
			setRole('guest');
			renderRow(pilot(), { nameable: true });
			expect(within(cell('Title')).getByTestId('track-edition')).toHaveTextContent('Extended');
			expect(within(cell('Title')).queryByRole('textbox', { name: 'Edition name' })).toBeNull();
			cleanup();
			renderRow({ ...pilot(), edition: null }, { nameable: true });
			expect(within(cell('Title')).queryByTestId('track-edition')).toBeNull();
		});

		it('a cut-off title gets a hidden tooltip with the full title', () => {
			const restore = measureAsCutOff();
			try {
				renderRow(pilot());
				const tip = cell('Title').querySelector<HTMLElement>(':scope > .tooltip')!;
				expect(tip).toHaveAttribute('aria-hidden', 'true');
				expect(text(tip)).toBe('Pilot (2008)');
				expect(cell('Title')).toHaveClass('has-tooltip');
			} finally {
				restore();
			}
		});

		it('renders the note under the name', () => {
			const note = createRawSnippet(() => ({ render: () => '<span data-testid="row-note">Kept first</span>' }));
			renderRow(pilot(), { note });
			expect(within(cell('Title')).getByTestId('row-note')).toHaveTextContent('Kept first');
		});

		it('swaps a broken track poster for the poster fallback', async () => {
			renderRow(pilot());
			const img = cell('Title').querySelector('img[data-poster]') as HTMLImageElement;
			await fireEvent.error(img);
			expect(cell('Title').querySelector('img[data-poster]')).toBeNull();
			expect(cell('Title').querySelector('.poster-image-fallback.job-detail-track-poster')).not.toBeNull();
		});

		it('shows an untitled track under the job title and year', () => {
			renderRow(failed());
			expect(titleText()).toBe('Test Movie (2024)');
			expect(cell('Title').querySelector('img')).toBeNull();
		});

		it('shows the chips that tell a title apart, with their tone', () => {
			const chips: RowChip[] = [
				{ testid: 'track-angle', text: 'Angle 2', tone: 'info' },
				{ testid: 'track-unrippable', text: "Not in MakeMKV's list", tone: 'warning' }
			];
			renderRow(pilot(), { chips });
			expect(within(cell('Title')).getByTestId('track-angle')).toHaveClass('chip', 'chip-sm', 'chip-info');
			expect(within(cell('Title')).getByTestId('track-unrippable')).toHaveClass('chip-warning');
		});

		it('labels an untitled track like a titled one: chips, class label and category', () => {
			setRole('guest');
			renderRow(failed(), {
				chips: [{ testid: 'track-3d', text: '3D', tone: 'info' }],
				classLabel: { text: 'Alternate cut', tone: 'info' }
			});
			expect(within(cell('Title')).getByTestId('track-3d')).toHaveTextContent('3D');
			expect(within(cell('Title')).getByTestId('track-class-label')).toHaveTextContent('Alternate cut');
		});

		it('shows an untitled track under Untitled when the job has no title or year', () => {
			renderRow(createTrack({ id: 'trk_1', status: 'done' }), { job: { title: null, year: null } });
			expect(titleText()).toBe('Untitled');
		});

		it('shows a titled track without extras as just its title', () => {
			renderRow(createTrack({ id: 'trk_1', status: 'done', title: 'Bare' }));
			expect(titleText()).toBe('Bare');
			expect(cell('Title').querySelector('img')).toBeNull();
			expect(cell('Title').querySelector('a')).toBeNull();
		});

		it('does not toggle the edit when the IMDb link is clicked', async () => {
			renderRow(pilot());
			const link = within(cell('Title')).getByRole('link', { name: 'IMDb' });
			link.addEventListener('click', (e) => e.preventDefault());
			await fireEvent.click(link);
			expect(ontoggleedit).not.toHaveBeenCalled();
		});

		it('gives an admin a title button that calls ontoggleedit and reports the edit state', async () => {
			renderRow(pilot());
			const button = within(cell('Title')).getByRole('button', { name: 'Pilot (2008)' });
			expect(button).toHaveAttribute('aria-expanded', 'false');
			await fireEvent.click(button);
			expect(ontoggleedit).toHaveBeenCalledTimes(1);
			cleanup();
			renderRow(pilot(), { editing: true });
			expect(within(cell('Title')).getByRole('button', { name: 'Pilot (2008)' })).toHaveAttribute(
				'aria-expanded',
				'true'
			);
		});

		it('opens the edit from the job title of an untitled track too', async () => {
			renderRow(bare(), { job: { title: 'Show', year: 2001 } });
			await fireEvent.click(within(cell('Title')).getByRole('button', { name: /^Show/ }));
			expect(ontoggleedit).toHaveBeenCalledTimes(1);
		});

		it('gives a guest no title button, and a click on the cell calls nothing', async () => {
			setRole('guest');
			renderRow(pilot());
			expect(within(cell('Title')).queryByRole('button')).not.toBeInTheDocument();
			await fireEvent.click(cell('Title'));
			expect(ontoggleedit).not.toHaveBeenCalled();
			cleanup();
			renderRow(bare());
			expect(within(cell('Title')).queryByRole('button')).not.toBeInTheDocument();
		});
	});

	describe('the Category column', () => {
		it('shows a non-admin the category as text', () => {
			setRole('guest');
			renderRow(createTrack({ id: 'trk_9', index: 9, title: 'Making Of', role: null, category: 'extra' }), {
				phase: 'review'
			});
			expect(text(cell('Category'))).toBe('Extra');
			expect(within(cell('Category')).queryByRole('combobox')).toBeNull();
		});

		it('shows no category on a track the API gave none, or on an episode', () => {
			setRole('guest');
			renderRow(createTrack({ id: 'trk_9', index: 9, title: 'Making Of', role: 'trailer', category: null }));
			expect(text(cell('Category'))).toBe('');
			cleanup();
			renderRow(pilot());
			expect(text(cell('Category'))).toBe('');
		});

		it("shows a reader no category on a copy of another title, whose category is that title's", () => {
			setRole('guest');
			const film = { id: 'trk_9', index: 9, title: 'Film', role: null, category: 'main' as const };
			renderRow(createTrack({ ...film, title_class: 'primary' }), { phase: 'review' });
			expect(text(cell('Category'))).toBe('Main feature');
			cleanup();
			renderRow(createTrack({ ...film, title_class: 'duplicate', title_class_ref: '00800.mpls' }), {
				phase: 'review'
			});
			expect(text(cell('Category'))).toBe('');
		});

		it('gives an admin the category select before the start, on titled and untitled tracks', () => {
			renderRow(pilot(), { phase: 'review' });
			expect(within(cell('Category')).getByRole('combobox', { name: 'Category for track 1' })).toBeInTheDocument();
			expect(within(cell('Title')).queryByRole('combobox')).toBeNull();
			cleanup();
			renderRow(failed(), { phase: 'review' });
			expect(within(cell('Category')).getByRole('combobox', { name: 'Category for track 2' })).toBeInTheDocument();
		});

		it.each(['data_dump', 'disc_backup'] as const)(
			'offers no category on a %s row: it has no extras routing',
			(kind) => {
				renderRow(createTrack({ id: 'trk_7', index: 7, kind, title: 'Disc image', category: 'main' }));
				expect(within(cell('Category')).queryByRole('combobox', { name: /Category/ })).toBeNull();
				expect(text(cell('Category'))).toBe('');
				cleanup();
				setRole('guest');
				renderRow(createTrack({ id: 'trk_7', index: 7, kind, title: 'Disc image', category: 'main' }));
				expect(text(cell('Category'))).toBe('');
			}
		);

		it('shows the category as text after the start', () => {
			renderRow(createTrack({ id: 'trk_9', index: 9, title: 'Making Of', category: 'extra' }), { phase: 'live' });
			expect(within(cell('Category')).queryByRole('combobox')).toBeNull();
			expect(text(cell('Category'))).toBe('Extra');
		});

		it('reloads the job once the category is saved', async () => {
			const ontrackedited = vi.fn();
			renderRow(pilot(), { ontrackedited, phase: 'review' });
			await fireEvent.change(within(cell('Category')).getByRole('combobox', { name: 'Category for track 1' }), {
				target: { value: 'trailer' }
			});
			await waitFor(() => expect(ontrackedited).toHaveBeenCalled());
		});
	});

	describe('the Episode column', () => {
		it('is absent unless the tracks are a series', () => {
			renderRow(pilot());
			expect(row().querySelector('td[data-label="Episode"]')).toBeNull();
		});

		it('names the episode from the preview', () => {
			renderRow(pilot(), { tracksAreSeries: true, preview: previewItem('trk_1', 'Show - S01E01.mkv') });
			expect(text(cell('Episode'))).toBe('Show - S01E01.mkv');
		});

		it('names the episode by number and name, or by number alone', () => {
			renderRow(pilot(), { tracksAreSeries: true });
			expect(text(cell('Episode'))).toBe('1 First');
			cleanup();
			renderRow(failed(), { tracksAreSeries: true });
			expect(text(cell('Episode'))).toBe('2');
		});

		it('shows a dash when the track has no episode', () => {
			renderRow(bare(), { tracksAreSeries: true });
			expect(text(cell('Episode'))).toBe('-');
		});

		it('lets an admin number the episode at review and reloads the job', async () => {
			vi.mocked(updateTrack).mockResolvedValue(undefined as never);
			renderRow(pilot(), { tracksAreSeries: true, phase: 'review', job: { status: 'awaiting_review' } });
			const input = within(cell('Episode')).getByRole('textbox', { name: 'Episode number of track 1' });
			expect(input).toHaveValue('1');
			expect(within(cell('Episode')).getByTestId('track-episode-name')).toHaveTextContent('First');
			await fireEvent.change(input, { target: { value: '3' } });
			await waitFor(() => expect(ontrackedited).toHaveBeenCalledTimes(1));
			expect(updateTrack).toHaveBeenCalledWith(expect.any(String), 'trk_1', { episode_number: 3 });
		});

		it('shows why an episode number did not save', async () => {
			vi.mocked(updateTrack).mockRejectedValue(new Error('denied'));
			renderRow(pilot(), { tracksAreSeries: true, phase: 'review', job: { status: 'awaiting_review' } });
			await fireEvent.change(within(cell('Episode')).getByRole('textbox'), { target: { value: '' } });
			expect(await within(cell('Episode')).findByRole('alert')).toHaveTextContent('denied');
			expect(ontrackedited).not.toHaveBeenCalled();
		});

		it('shows why a first episode number did not save, on a title that has none', async () => {
			vi.mocked(updateTrack).mockRejectedValue(new Error('denied'));
			const unplaced = () => ({ ...bare(), episode_number: undefined }) as unknown as TrackView;
			const view = renderRow(unplaced(), {
				tracksAreSeries: true,
				phase: 'review',
				job: { status: 'awaiting_review' }
			});
			const input = within(cell('Episode')).getByRole('textbox');
			await fireEvent.change(input, { target: { value: '2' } });
			expect(await within(cell('Episode')).findByRole('alert')).toHaveTextContent('denied');
			// Nothing was stored, so the field is empty again; a reload with still no episode keeps the error.
			await waitFor(() => expect(input).toHaveValue(''));
			await view.rerender({ job: createJob({ status: 'awaiting_review' }), track: unplaced() });
			expect(within(cell('Episode')).getByRole('alert')).toHaveTextContent('denied');
		});

		it('waits for the reload before it shows the stored episode again', async () => {
			vi.mocked(updateTrack).mockResolvedValue(undefined as never);
			let reloaded!: () => void;
			const reload = vi.fn(() => new Promise<void>((r) => (reloaded = r)));
			renderRow(pilot(), {
				tracksAreSeries: true,
				phase: 'review',
				job: { status: 'awaiting_review' },
				ontrackedited: reload
			});
			const input = within(cell('Episode')).getByRole('textbox');
			// Cleared: the server puts the automatic number back, the same one, so the row's track does not change.
			await fireEvent.change(input, { target: { value: '' } });
			await waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
			expect(input).toHaveValue('');
			reloaded();
			await waitFor(() => expect(input).toHaveValue('1'));
		});

		it('drops the episode save error when the field is edited again', async () => {
			vi.mocked(updateTrack).mockRejectedValue(new Error('denied'));
			renderRow(pilot(), { tracksAreSeries: true, phase: 'review', job: { status: 'awaiting_review' } });
			const input = within(cell('Episode')).getByRole('textbox');
			await fireEvent.change(input, { target: { value: '' } });
			expect(await within(cell('Episode')).findByRole('alert')).toHaveTextContent('denied');
			await fireEvent.input(input, { target: { value: '4' } });
			expect(within(cell('Episode')).queryByRole('alert')).toBeNull();
		});

		it('keeps the episode save error through a reload until the episode itself changes', async () => {
			vi.mocked(updateTrack).mockRejectedValue(new Error('denied'));
			const view = renderRow(pilot(), { tracksAreSeries: true, phase: 'review', job: { status: 'awaiting_review' } });
			await fireEvent.change(within(cell('Episode')).getByRole('textbox'), { target: { value: '' } });
			expect(await within(cell('Episode')).findByRole('alert')).toHaveTextContent('denied');
			// A poll swaps in a new job and track object with the same episode: the error stays.
			await view.rerender({ job: createJob({ status: 'awaiting_review' }), track: { ...pilot() } });
			expect(within(cell('Episode')).getByRole('alert')).toHaveTextContent('denied');
			// The track's saved episode changes: the error is stale and goes.
			await view.rerender({ job: createJob({ status: 'awaiting_review' }), track: { ...pilot(), episode_number: 5 } });
			expect(within(cell('Episode')).queryByRole('alert')).toBeNull();
		});

		it('keeps the episode read-only after the start and for a non-admin', () => {
			renderRow(pilot(), { tracksAreSeries: true, phase: 'live' });
			expect(within(cell('Episode')).queryByRole('textbox')).toBeNull();
			cleanup();
			setRole('guest');
			renderRow(pilot(), { tracksAreSeries: true, phase: 'review', job: { status: 'awaiting_review' } });
			expect(within(cell('Episode')).queryByRole('textbox')).toBeNull();
			expect(text(cell('Episode'))).toBe('1 First');
		});
	});

	it('hands the Filename cell to the editor for an admin, and shows a guest the name alone', async () => {
		renderRow(pilot(), { preview: previewItem('trk_1', 'Show - S01E01.mkv') });
		await fireEvent.click(within(cell('Filename')).getByRole('button', { name: 'Edit filename for track 1' }));
		expect(within(cell('Filename')).getByRole('textbox', { name: 'filename for track 1' })).toHaveValue(
			'Show - S01E01.mkv'
		);
		cleanup();
		setRole('guest');
		renderRow(pilot(), { preview: previewItem('trk_1', 'Show - S01E01.mkv') });
		expect(within(cell('Filename')).queryByRole('button', { name: 'Edit filename for track 1' })).toBeNull();
		expect(within(cell('Filename')).getByText('Show - S01E01.mkv')).toBeInTheDocument();
		setRole('admin');
	});

	it('saves a name typed in the Filename cell on its own track and reloads', async () => {
		vi.mocked(updateTrack).mockResolvedValue({} as never);
		renderRow(pilot(), { job: { id: 'job_9' }, preview: previewItem('trk_1', 'Show - S01E01.mkv') });
		await fireEvent.click(within(cell('Filename')).getByRole('button', { name: 'Edit filename for track 1' }));
		const input = within(cell('Filename')).getByRole('textbox', { name: 'filename for track 1' });
		await fireEvent.input(input, { target: { value: 'Pilot.mkv' } });
		await fireEvent.click(within(cell('Filename')).getByRole('button', { name: 'Save' }));
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_9', 'trk_1', { custom_filename: 'Pilot.mkv' }));
		await waitFor(() => expect(ontrackedited).toHaveBeenCalledTimes(1));
	});

	it.each([
		['the operator', 'manual', true],
		['a disc database', 'thediscdb', false]
	])('offers "Use generated name" for a filename %s set: %s', async (_who, source, offered) => {
		const track = { ...pilot(), identity_provenance: { custom_filename: source } };
		renderRow(track, { preview: previewItem('trk_1', 'my-pilot.mkv') });
		await fireEvent.click(within(cell('Filename')).getByRole('button', { name: 'Edit filename for track 1' }));
		expect(within(cell('Filename')).queryAllByRole('button', { name: /Use generated name/ })).toHaveLength(
			offered ? 1 : 0
		);
	});

	it('shows the preview name with a custom badge, else excluded, else a dash, in Filename', () => {
		renderRow(pilot(), { preview: previewItem('trk_1', 'Show - S01E01.mkv') });
		expect(text(cell('Filename'))).toBe('Show - S01E01.mkv custom');
		expect(cell('Filename')).toHaveAttribute('title', 'Show - S01E01.mkv');
		cleanup();
		renderRow(bare(), { preview: previewItem('trk_3', 'Show - S01E03.mkv') });
		expect(text(cell('Filename'))).toBe('Show - S01E03.mkv');
		expect(within(cell('Filename')).queryByText('custom')).not.toBeInTheDocument();
		cleanup();
		renderRow(failed());
		expect(text(cell('Filename'))).toBe('excluded');
		cleanup();
		renderRow(bare());
		expect(text(cell('Filename'))).toBe('-');
		expect(cell('Filename')).toHaveAttribute('title', '');
	});

	it('shows the duration, else the expected duration with a tilde, else a dash', () => {
		renderRow(pilot());
		expect(text(cell('Length'))).toBe('45:50');
		cleanup();
		renderRow(failed());
		expect(text(cell('Length'))).toBe('~10:00');
		cleanup();
		renderRow(bare());
		expect(text(cell('Length'))).toBe('-');
	});

	it('shows the size label', () => {
		renderRow(pilot());
		expect(text(cell('Size'))).not.toBe('');
	});

	it('has no Kind cell', () => {
		renderRow(pilot());
		expect(row().querySelector('td[data-label="Kind"]')).toBeNull();
		expect(Array.from(row().querySelectorAll('td'), (c) => c.dataset.label)).toEqual([
			'#',
			'Title',
			'Category',
			'Filename',
			'Length',
			'Size',
			'Rip',
			'Rip status',
			'Transcode'
		]);
	});

	it('labels the tick cell Transcode before a rip of the whole disc, as the column is headed', () => {
		renderRow(pilot(), { phase: 'review', job: { rip_plan: plan('mkv_all') } });
		expect(row().querySelector('td[data-label="Rip"]')).toBeNull();
		expect(cell('Transcode').querySelector('input[type="checkbox"]')).not.toBeNull();
	});

	it('review phase has no Rip status or Transcode cells', () => {
		renderRow(pilot(), { phase: 'review' });
		expect(row().querySelector('td[data-label="Rip status"]')).toBeNull();
		expect(row().querySelector('td[data-label="Transcode"]')).toBeNull();
		expect(cell('Rip').querySelector('input[type="checkbox"]')).not.toBeNull();
	});

	it('live phase keeps the tick editable for a ripped title', async () => {
		renderRow(pilot(), { phase: 'live', job: { status: 'ripped', rip_invocation: 'per_title' } });
		const box = within(cell('Rip')).getByRole('checkbox');
		expect(box).toBeEnabled();
		await fireEvent.click(box);
		expect(onexcludedchange).toHaveBeenLastCalledWith('trk_1', true);
	});

	it('shows rip status, with the attempt count only after a retry', () => {
		renderRow(pilot());
		expect(text(cell('Rip status'))).toContain('x2');
		cleanup();
		renderRow(failed());
		expect(text(cell('Rip status'))).not.toContain('x1');
		expect(text(cell('Rip status'))).toContain('Failed');
	});

	it('shows transcode status with fps only while in progress, else a dash', () => {
		renderRow(pilot());
		expect(text(cell('Transcode'))).toContain('12.5 fps (avg 10.0)');
		cleanup();
		renderRow(failed());
		expect(text(cell('Transcode'))).toBe('-');
	});

	it('shows transcode status without fps when the encoder has not reported a rate', () => {
		renderRow(createTrack({ id: 'trk_1', status: 'done', transcode_status: 'in_progress', transcode_fps: null }));
		expect(text(cell('Transcode'))).not.toContain('fps');
		cleanup();
		renderRow(createTrack({ id: 'trk_2', status: 'done', transcode_status: 'done', transcode_fps: 30 }));
		expect(text(cell('Transcode'))).not.toContain('fps');
	});

	it('says "Waiting for files" for a queued encode whose staged copy is not ready', () => {
		const stage = { status: 'pending', bytes_durable: 0, attempts: 0 } as TrackView['stage'];
		renderRow(createTrack({ id: 'trk_1', status: 'done', transcode_status: 'queued', stage }));
		expect(text(cell('Transcode'))).toBe('Waiting for files');
		cleanup();
		renderRow(createTrack({ id: 'trk_1', status: 'done', transcode_status: 'queued', stage: null }));
		expect(text(cell('Transcode'))).not.toContain('Waiting for files');
	});

	it('adds a staging line under a track whose copy has not finished, and none once staged', () => {
		const stage = (status: string) =>
			({ status, bytes_durable: 0, attempts: 1, last_error: 'boom' }) as TrackView['stage'];
		renderRow(createTrack({ id: 'trk_1', status: 'done', stage: stage('failed') }));
		expect(screen.getByTestId('track-stage-row')).toBeInTheDocument();
		cleanup();
		renderRow(createTrack({ id: 'trk_1', status: 'done', stage: stage('staged') }));
		expect(screen.queryByTestId('track-stage-row')).toBeNull();
		cleanup();
		renderRow(createTrack({ id: 'trk_1', status: 'done', stage: null }));
		expect(screen.queryByTestId('track-stage-row')).toBeNull();
	});

	it("shows a failed track's last error under its row, and nothing for other cases", () => {
		renderRow(failed());
		expect(screen.getByText('MakeMKV exited 1')).toBeInTheDocument();
		expect(screen.getAllByText('Error:')).toHaveLength(1);
		cleanup();
		renderRow(createTrack({ id: 'trk_4', index: 4, status: 'failed', last_error: null }));
		expect(screen.queryByText('Error:')).not.toBeInTheDocument();
		cleanup();
		renderRow(createTrack({ id: 'trk_5', index: 5, status: 'done', last_error: 'stale error' }));
		expect(screen.queryByText('stale error')).not.toBeInTheDocument();
	});

	describe('the Rip column', () => {
		it('calls onexcludedchange with the track id and the new value', async () => {
			renderRow(pilot());
			const box = screen.getByRole('checkbox') as HTMLInputElement;
			expect(box.checked).toBe(true);
			await fireEvent.click(box);
			expect(onexcludedchange).toHaveBeenLastCalledWith('trk_1', true);
			cleanup();
			renderRow(failed());
			const other = screen.getByRole('checkbox') as HTMLInputElement;
			expect(other.checked).toBe(false);
			await fireEvent.click(other);
			expect(onexcludedchange).toHaveBeenLastCalledWith('trk_2', false);
		});

		it('words the box by what a tick does', () => {
			renderRow(pilot(), { job: { status: 'awaiting_review', rip_plan: plan('per_title') } });
			expect(screen.getByRole('checkbox')).toHaveAttribute('title', 'Rip and transcode this title');
			cleanup();
			renderRow(pilot(), { job: { status: 'ripped', rip_invocation: 'per_title' } });
			expect(screen.getByRole('checkbox')).toHaveAttribute('title', 'Include this title in the transcode');
		});

		it('disables the box of a title that was not ripped', () => {
			renderRow(createTrack({ id: 'trk_3', index: 3, status: 'skipped', excluded: true }), {
				job: { status: 'ripped', rip_invocation: 'per_title' }
			});
			const box = screen.getByRole('checkbox');
			expect(box).toBeDisabled();
			expect(box).toHaveAttribute('title', 'Not ripped: unticked before a per-title rip reached it, or cancelled');
		});

		it("disables the box of a title MakeMKV can't rip", () => {
			renderRow(createTrack({ id: 'trk_9', index: 9, unrippable: true }), {
				phase: 'review',
				job: { status: 'awaiting_review' }
			});
			const box = screen.getByRole('checkbox');
			expect(box).toBeDisabled();
			expect(box).toHaveAttribute('title', NOT_LISTED_LABEL);
		});

		it('shows why the last toggle failed under the checkbox', () => {
			renderRow(pilot(), { excludeError: 'denied' });
			expect(screen.getByRole('alert')).toHaveTextContent('denied');
			expect(screen.getByRole('checkbox')).toBeInTheDocument();
		});

		it('shows no toggle error by default', () => {
			renderRow(pilot());
			expect(screen.queryByRole('alert')).not.toBeInTheDocument();
		});

		it('shows a non-admin Included or Excluded as text', () => {
			setRole('guest');
			renderRow(pilot());
			expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
			expect(text(cell('Rip'))).toBe('Included');
			cleanup();
			renderRow(failed());
			expect(text(cell('Rip'))).toBe('Excluded');
		});
	});

	describe('the title search row', () => {
		const picked = { title: 'Picked', year: 2001, kind: 'movie', poster_url: null, provider_id: 'tt3333' };

		it('renders only while editing', () => {
			renderRow(pilot());
			expect(screen.queryByRole('button', { name: 'Search' })).not.toBeInTheDocument();
			cleanup();
			renderRow(pilot(), { editing: true });
			expect(screen.getByRole('button', { name: 'Search' })).toBeInTheDocument();
		});

		it('offers the Manual title source while editing', () => {
			renderRow(pilot(), { editing: true });
			expect(screen.getByRole('radio', { name: 'Manual' })).toBeInTheDocument();
		});

		it('calls oncloseedit from its close button', async () => {
			renderRow(pilot(), { editing: true });
			await fireEvent.click(screen.getByTitle('Close'));
			expect(oncloseedit).toHaveBeenCalledTimes(1);
		});

		it('calls ontitleapplied on applying a match', async () => {
			vi.mocked(searchMetadata).mockResolvedValue({ candidates: [picked] });
			vi.mocked(updateTrack).mockResolvedValue(undefined as never);
			renderRow(pilot(), { editing: true });
			await fireEvent.input(screen.getByRole('textbox', { name: 'Title' }), { target: { value: 'query' } });
			await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
			await fireEvent.click(await screen.findByRole('button', { name: 'Use this match' }));
			await waitFor(() => expect(ontitleapplied).toHaveBeenCalledTimes(1));
		});
	});

	describe('rip row', () => {
		const live = (trackId: string | null, pct = 42): LiveSample => ({
			pct,
			etaSeconds: 600,
			fps: null,
			avgFps: null,
			pass: null,
			bytesDone: null,
			bytesTotal: null,
			rateBps: null,
			trackId,
			// The fixture track's attempts, so the row takes the sample as its current attempt's.
			attempts: createTrack().attempts
		});
		const ripping = { status: 'ripping', disc_type: 'bluray' } as const;

		beforeEach(() => {
			ripTrack.mockReset().mockReturnValue(null);
			jobLiveGet.mockReset().mockReturnValue({ rip: null, transcode: null });
			sendsTrackFigures.mockReset().mockReturnValue(false);
		});

		it('shows the active title its figures beside the status', () => {
			jobLiveGet.mockReturnValue({ rip: live('trk_1'), transcode: null });
			ripTrack.mockReturnValue(live('trk_1'));
			renderRow(createTrack({ id: 'trk_1', status: 'in_progress' }), { job: ripping });
			expect(screen.getByTestId('track-rip-row')).toHaveTextContent('42%');
		});

		it('shows no rip row on a title other than the one being saved', () => {
			jobLiveGet.mockReturnValue({ rip: live('trk_2'), transcode: null });
			renderRow(createTrack({ id: 'trk_1', status: 'in_progress' }), { job: ripping });
			expect(screen.queryByTestId('track-rip-row')).toBeNull();
		});

		it('shows no rip row once the track is done or failed', () => {
			jobLiveGet.mockReturnValue({ rip: live('trk_1'), transcode: null });
			renderRow(createTrack({ id: 'trk_1', status: 'done' }), { job: ripping });
			renderRow(createTrack({ id: 'trk_1', status: 'failed' }), { job: ripping });
			expect(screen.queryByTestId('track-rip-row')).toBeNull();
		});

		it('shows no rip row when the job is not ripping', () => {
			renderRow(createTrack({ id: 'trk_1', status: 'in_progress' }), { job: { ...ripping, status: 'ripped' } });
			expect(screen.queryByTestId('track-rip-row')).toBeNull();
		});

		it('waits for MakeMKV on the in-progress title before any report', () => {
			renderRow(createTrack({ id: 'trk_1', status: 'in_progress' }), { job: ripping });
			expect(screen.getByText('Waiting for MakeMKV')).toBeInTheDocument();
		});

		it('on a CD with every row in progress, shows only the reported track', () => {
			const cd = { status: 'ripping', disc_type: 'cd' } as const;
			jobLiveGet.mockReturnValue({ rip: live('trk_2'), transcode: null });
			renderRow(createTrack({ id: 'trk_1', status: 'in_progress' }), { job: cd });
			expect(screen.queryByTestId('track-rip-row')).toBeNull();
			cleanup();
			ripTrack.mockReturnValue(live('trk_2', 7));
			renderRow(createTrack({ id: 'trk_2', status: 'in_progress' }), { job: cd });
			expect(screen.getByTestId('track-rip-row')).toHaveTextContent('7%');
		});

		// A rip that never sends the `track_*` keys (a dd data copy, a MakeMKV backup, a CD with no track
		// durations): the store holds no track sample, so the row draws the job-level report naming the track.
		it.each(['data', 'bluray', 'cd'] as const)(
			'on a %s rip with no per-track figures, shows the job-level percent, time left and transfer',
			(discType) => {
				jobLiveGet.mockReturnValue({
					rip: { ...live('trk_1', 30), attempts: undefined, bytesDone: 3e9, bytesTotal: 1e10, rateBps: 2e7 },
					transcode: null
				});
				renderRow(createTrack({ id: 'trk_1', status: 'in_progress' }), {
					job: { status: 'ripping', disc_type: discType }
				});
				const row = screen.getByTestId('track-rip-row');
				expect(row).toHaveTextContent('30%');
				expect(row).toHaveTextContent('10m left');
				expect(row).toHaveTextContent(/\/s/);
				expect(row).not.toHaveTextContent('Waiting');
			}
		);

		it('on a title rip that sends per-track figures, a new title waits instead of showing the disc-wide percent', () => {
			sendsTrackFigures.mockReturnValue(true);
			jobLiveGet.mockReturnValue({ rip: { ...live('trk_2', 62), attempts: undefined }, transcode: null });
			renderRow(createTrack({ id: 'trk_2', status: 'in_progress' }), { job: ripping });
			const row = screen.getByTestId('track-rip-row');
			expect(row).toHaveTextContent('Waiting for MakeMKV');
			expect(row).not.toHaveTextContent('62%');
		});

		it('on a CD with no report yet, shows no row', () => {
			renderRow(createTrack({ id: 'trk_1', status: 'in_progress' }), { job: { status: 'ripping', disc_type: 'cd' } });
			expect(screen.queryByTestId('track-rip-row')).toBeNull();
		});
	});
});

describe('JobTrackRow CD song titles', () => {
	const song = { number: 1, title: 'Birds', rawTitle: 'Birds', durationLabel: '-' };
	const audio = (over: Partial<TrackView> = {}) =>
		createTrack({ id: 'trk_a', index: 1, kind: 'audio_track', title: 'Two Windows', ...over });

	beforeEach(() => {
		ontoggleedit.mockReset();
		setRole('admin');
	});
	afterEach(cleanup);

	it("shows a CD audio row's song title", () => {
		renderRow(audio(), { job: { disc_type: 'cd' }, musicTracks: [song], canEditSongs: true });
		expect(within(cell('Name')).getByText('Birds')).toBeInTheDocument();
	});

	it('edits the song title in place and reports the track number', async () => {
		const onsongsave = vi.fn().mockResolvedValue(undefined);
		renderRow(audio(), { job: { disc_type: 'cd' }, musicTracks: [song], canEditSongs: true, onsongsave });
		await fireEvent.click(within(cell('Name')).getByRole('button', { name: 'Edit Track 1 title' }));
		const input = within(cell('Name')).getByRole('textbox');
		await fireEvent.input(input, { target: { value: 'Birds Flying High' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		await waitFor(() => expect(onsongsave).toHaveBeenCalledWith(1, 'Birds Flying High'));
		expect(ontoggleedit).not.toHaveBeenCalled();
	});

	it('keeps the title search toggle on a non-audio CD row and on a video row', async () => {
		renderRow(audio({ kind: 'data_dump' }), { job: { disc_type: 'cd' }, musicTracks: [song], canEditSongs: true });
		await fireEvent.click(within(cell('Title')).getByRole('button'));
		expect(ontoggleedit).toHaveBeenCalledTimes(1);
		cleanup();
		renderRow({ ...pilot(), edition: null }, { musicTracks: [song], canEditSongs: true });
		await fireEvent.click(within(cell('Title')).getByRole('button'));
		expect(ontoggleedit).toHaveBeenCalledTimes(2);
	});

	it("leaves a song's output name as it is: a CD names its files from the tracklist", () => {
		renderRow(audio(), {
			job: { disc_type: 'cd' },
			musicTracks: [song],
			canEditSongs: true,
			preview: previewItem('trk_a', '01 - Birds.flac')
		});
		expect(within(cell('Filename')).queryByRole('button')).toBeNull();
		expect(within(cell('Filename')).getByText('01 - Birds.flac')).toBeInTheDocument();
	});

	it('shows the song title without an editor when songs cannot be edited', () => {
		renderRow(audio(), { job: { disc_type: 'cd' }, musicTracks: [song], canEditSongs: false });
		expect(within(cell('Name')).queryByRole('button')).not.toBeInTheDocument();
		expect(within(cell('Name')).getByText('Birds')).toBeInTheDocument();
	});
});

describe('JobTrackRow, the Edition column of a film', () => {
	beforeEach(() => setRole('admin'));
	afterEach(() => cleanup());

	it('puts the edition in its own cell after Title', () => {
		renderRow(pilot(), { editionColumn: true });
		const labels = [...row().querySelectorAll('td')].map((td) => td.dataset.label);
		expect(labels.slice(0, 3)).toEqual(['#', 'Title', 'Edition']);
		expect(within(cell('Edition')).getByRole('textbox', { name: 'Edition name' })).toHaveValue('Extended');
		expect(within(cell('Title')).queryByRole('textbox', { name: 'Edition name' })).toBeNull();
	});

	it('leaves the cell empty for a title that is not a version', () => {
		renderRow({ ...pilot(), edition: null }, { editionColumn: true });
		expect(cell('Edition')).toBeInTheDocument();
		expect(text(cell('Edition'))).toBe('');
	});

	it('shows the edition as text once the transcode has started', () => {
		renderRow(pilot(), {
			editionColumn: true,
			job: { status: 'ripped', transcode_progress: { state: 'transcoding' } as JobView['transcode_progress'] }
		});
		expect(within(cell('Edition')).queryByRole('textbox')).toBeNull();
		expect(text(cell('Edition'))).toBe('Extended');
	});
});
