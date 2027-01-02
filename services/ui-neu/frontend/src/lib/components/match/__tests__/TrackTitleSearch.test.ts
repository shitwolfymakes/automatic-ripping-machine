import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { renderComponent, screen, fireEvent, cleanup, waitFor } from '$lib/testing/render';
import type { MediaType, ProviderRecordView, TrackView } from '$lib/types/api.gen';
import TrackTitleSearch from '../TrackTitleSearch.svelte';
import { createTrack } from '../../../__fixtures__/job';

// The per-track title editor: Match uses the standard title search panel
// (its form, picker and paging are pinned through TitleSearch's tests), Manual
// sets the title by hand. Open arms the coverage tool reports are Svelte's,
// each a `{...}` that compiles to `(...) ?? ''`: the heading's `{track.index}`
// (a required number) and the edition help's `edition-help-{track.id}`
// (a required string).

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
import * as authStore from '$lib/stores/auth';
const setRole = (authStore as unknown as { __setRole: (r: string | null) => void }).__setRole;

vi.mock('$lib/api/jobs', () => ({
	searchMetadata: vi.fn(),
	fetchMediaDetail: vi.fn(),
	fetchMatchDetails: vi.fn(),
	clearTrackTitle: vi.fn(),
	updateTrack: vi.fn()
}));

vi.mock('$lib/stores/config', async () => {
	const { writable } = await import('svelte/store');
	return {
		searchProviders: writable({ movie: 'omdb', tv: 'tvmaze' }),
		keyedSources: writable({ tmdb: true, omdb: true, tvdb: true })
	};
});

import { searchMetadata, fetchMediaDetail, fetchMatchDetails, clearTrackTitle, updateTrack } from '$lib/api/jobs';
const mockSearch = vi.mocked(searchMetadata);
const mockDetail = vi.mocked(fetchMediaDetail);
const mockDetails = vi.mocked(fetchMatchDetails);
const mockClear = vi.mocked(clearTrackTitle);
const mockUpdate = vi.mocked(updateTrack);

beforeEach(() => {
	mockDetails.mockResolvedValue({ candidates: [] });
	mockUpdate.mockResolvedValue(undefined as never);
	mockClear.mockResolvedValue(undefined as never);
});

afterEach(() => {
	cleanup();
	vi.clearAllMocks();
	setRole('admin');
});

function cand(o: Partial<ProviderRecordView> = {}): ProviderRecordView {
	return { title: 'Picked', year: 2021, kind: 'movie', poster_url: null, provider_id: 'tt1', ...o };
}

interface RenderProps {
	track?: Partial<TrackView>;
	mediaType?: MediaType | null;
	onapply?: () => void;
	onclear?: () => void;
	onclose?: () => void;
}

function show({ track = {}, ...rest }: RenderProps = {}) {
	return renderComponent(TrackTitleSearch, {
		props: { jobId: 'job_1', track: createTrack({ id: 'trk_1', ...track }), ...rest }
	});
}

function deferred<T = void>() {
	let resolve!: (v: T) => void;
	let reject!: (e: unknown) => void;
	const promise = new Promise<T>((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

const titleBox = () => screen.getByRole('textbox', { name: 'Title' });
const field = (label: string) => screen.getByLabelText(label) as HTMLInputElement;
// The search box is also labelled Title; the edit field has no aria-label.
const editTitle = () =>
	screen.getAllByLabelText('Title').find((el) => !el.hasAttribute('aria-label')) as HTMLInputElement;
const type = (el: HTMLElement, value: string) => fireEvent.input(el, { target: { value } });
const useButton = () => screen.getByRole('button', { name: 'Use this match' });
const applyButton = () => screen.getByRole('button', { name: /^(Apply|Applying\.\.\.)$/ }) as HTMLButtonElement;

async function searchFor(candidates: ProviderRecordView[], query = 'q') {
	mockSearch.mockResolvedValue({ candidates });
	await type(titleBox(), query);
	await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
	await screen.findByRole('heading', { name: candidates[0].title });
}

async function manual() {
	await fireEvent.click(screen.getByRole('radio', { name: 'Manual' }));
}

describe('TrackTitleSearch header', () => {
	it('shows the Track <index> Title Override heading', () => {
		show({ track: { index: 3 } });
		expect(screen.getByText('Track 3 Title Override')).toBeInTheDocument();
	});

	it('shows Close only when onclose is passed and calls it', async () => {
		show();
		expect(screen.queryByRole('button', { name: 'Close' })).toBeNull();
		cleanup();
		const onclose = vi.fn();
		show({ onclose });
		await fireEvent.click(screen.getByRole('button', { name: 'Close' }));
		expect(onclose).toHaveBeenCalledOnce();
	});
});

describe('TrackTitleSearch match', () => {
	it('starts on Match with the standard search, blank, and searches nothing', () => {
		show({ track: { title: 'Set' } });
		expect(screen.getByRole('radio', { name: 'Match' })).toHaveAttribute('aria-checked', 'true');
		expect(titleBox()).toHaveValue('');
		expect(screen.getByRole('combobox', { name: 'Search with' })).toBeInTheDocument();
		expect(mockSearch).not.toHaveBeenCalled();
	});

	it.each([
		['a main track', { role: 'main' as const }, null, 'movie', 'omdb'],
		['an episode track', { role: 'episode' as const }, null, 'tv', 'tvmaze'],
		['an unset track of a TV job', { role: null }, 'tv' as const, 'tv', 'tvmaze'],
		['an unset track of a movie job', { role: null }, 'movie' as const, 'movie', 'omdb']
	])('%s searches %s', async (_n, track, mediaType, kind, source) => {
		show({ track, mediaType });
		await searchFor([cand()]);
		expect(mockSearch).toHaveBeenCalledWith('q', kind, source);
	});

	it("lists the results left and the selected match's detail right", async () => {
		show();
		await searchFor([cand({ title: 'One', provider_id: '1' }), cand({ title: 'Two', provider_id: '2' })]);
		expect(screen.getByText(/^2 results for q on OMDb/)).toBeInTheDocument();
		await fireEvent.click(screen.getByRole('button', { name: /^Two/ }));
		expect(await screen.findByRole('heading', { name: 'Two' })).toBeInTheDocument();
	});

	it("Use saves the match's title, year, type and poster, and leaves the track's edition as it is", async () => {
		const onapply = vi.fn();
		show({ track: { edition: "Director's Cut" }, onapply });
		await searchFor([cand({ title: 'Alien', year: 1979, poster_url: 'https://p/a.jpg' })]);
		await fireEvent.click(useButton());
		await waitFor(() =>
			expect(mockUpdate).toHaveBeenCalledWith('job_1', 'trk_1', {
				title: 'Alien',
				year: 1979,
				role: 'main',
				poster_url: 'https://p/a.jpg'
			})
		);
		expect(await screen.findByText('Track title updated')).toBeInTheDocument();
		expect(onapply).toHaveBeenCalledOnce();
	});

	it('Use on a series track whose episode the operator did not touch sends no episode fields', async () => {
		show({ track: { role: 'episode', episode_number: 3, episode_name: 'Pilot' } });
		await searchFor([cand({ title: 'Show', kind: 'tv' })]);
		await fireEvent.click(useButton());
		await waitFor(() => expect(mockUpdate).toHaveBeenCalledOnce());
		expect(mockUpdate.mock.calls[0][2]).toEqual({ title: 'Show', year: 2021, role: 'episode', poster_url: undefined });
	});

	it('a year edited before using is saved', async () => {
		show();
		await searchFor([cand({ title: 'Alien', year: 1979 })]);
		await fireEvent.click(screen.getByRole('button', { name: 'Edit before using' }));
		await type(field('Year'), '1980');
		await fireEvent.click(useButton());
		await waitFor(() => expect(mockUpdate).toHaveBeenCalledOnce());
		expect(mockUpdate.mock.calls[0][2]).toMatchObject({ title: 'Alien', year: 1980 });
	});

	it('an edition cleared elsewhere while the editor is open is not pinned again by Use', async () => {
		const { rerender } = show({ track: { edition: "Director's Cut" } });
		await searchFor([cand()]);
		await fireEvent.click(screen.getByRole('button', { name: 'Edit before using' }));
		expect(field('Edition').value).toBe("Director's Cut");
		await rerender({ jobId: 'job_1', track: createTrack({ id: 'trk_1', edition: null }) });
		expect(field('Edition').value).toBe('');
		await fireEvent.click(useButton());
		await waitFor(() => expect(mockUpdate).toHaveBeenCalledOnce());
		expect(mockUpdate.mock.calls[0][2]).not.toHaveProperty('edition');
	});

	it('an edition and episode the operator typed survive a track reload', async () => {
		const { rerender } = show({ track: { role: 'episode', edition: 'Cut', episode_number: 1, episode_name: 'A' } });
		await searchFor([cand({ title: 'Show', kind: 'tv' })]);
		await fireEvent.click(screen.getByRole('button', { name: 'Edit before using' }));
		await type(field('Edition'), 'Mine');
		await type(field('Episode'), '7');
		await rerender({
			jobId: 'job_1',
			track: createTrack({ id: 'trk_1', role: 'episode', edition: 'Theirs', episode_number: 2, episode_name: 'B' })
		});
		expect(field('Edition').value).toBe('Mine');
		expect(field('Episode').value).toBe('7');
		expect(field('Episode name').value).toBe('A');
	});

	it('a typed episode is sent once; the next Use sends only new changes', async () => {
		show({ track: { role: 'episode', episode_number: 4, episode_name: 'Old' } });
		await searchFor([cand({ title: 'Show', kind: 'tv' })]);
		await fireEvent.click(screen.getByRole('button', { name: 'Edit before using' }));
		await type(field('Episode'), '5');
		await fireEvent.click(useButton());
		await waitFor(() => expect(mockUpdate).toHaveBeenCalledOnce());
		expect(mockUpdate.mock.calls[0][2]).toMatchObject({ episode_number: 5, episode_name: 'Old' });
		await screen.findByText('Track title updated');
		await fireEvent.click(useButton());
		await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(2));
		expect(mockUpdate.mock.calls[1][2]).not.toHaveProperty('episode_number');
	});

	describe('an edition and episode typed in fields that are then closed are not saved', () => {
		const episodeTrack = { role: 'episode' as const, title: null, edition: null, episode_number: 1, episode_name: 'A' };
		const two = () => [
			cand({ title: 'One', kind: 'tv', provider_id: '1' }),
			cand({ title: 'Two', kind: 'tv', provider_id: '2' })
		];
		const toggleEdit = () => fireEvent.click(screen.getByRole('button', { name: 'Edit before using' }));
		const usedWith = async () => {
			await fireEvent.click(useButton());
			await waitFor(() => expect(mockUpdate).toHaveBeenCalledOnce());
			return mockUpdate.mock.calls[0][2];
		};

		it('another row is picked', async () => {
			show({ track: episodeTrack });
			await searchFor(two());
			await toggleEdit();
			await type(field('Episode'), '5');
			await type(field('Edition'), 'X');
			await fireEvent.click(screen.getByRole('button', { name: /^Two/ }));
			await waitFor(() => expect(screen.queryByLabelText('Edition')).toBeNull());
			expect(await usedWith()).toEqual({ title: 'Two', year: 2021, role: 'episode', poster_url: undefined });
		});

		it('Edit before using is closed again, and reopens on the track', async () => {
			show({ track: episodeTrack });
			await searchFor(two());
			await toggleEdit();
			await type(editTitle(), 'Typed');
			await type(field('Episode'), '5');
			await type(field('Episode name'), 'B');
			await toggleEdit();
			await toggleEdit();
			expect(field('Episode').value).toBe('1');
			expect(field('Episode name').value).toBe('A');
			await toggleEdit();
			expect(await usedWith()).toEqual({ title: 'One', year: 2021, role: 'episode', poster_url: undefined });
		});

		it('Manual is left for Match', async () => {
			show({ track: episodeTrack });
			await manual();
			await type(field('Episode'), '5');
			await type(field('Edition'), 'X');
			await fireEvent.click(screen.getByRole('radio', { name: 'Match' }));
			await searchFor(two());
			expect(await usedWith()).toEqual({ title: 'One', year: 2021, role: 'episode', poster_url: undefined });
		});

		it('Match is left for Manual', async () => {
			show({ track: { ...episodeTrack, title: 'Show' } });
			await searchFor(two());
			await toggleEdit();
			await type(field('Episode'), '5');
			await type(field('Edition'), 'X');
			await manual();
			expect(field('Episode').value).toBe('1');
			expect(field('Edition').value).toBe('');
			await fireEvent.click(applyButton());
			await waitFor(() => expect(mockUpdate).toHaveBeenCalledOnce());
			expect(mockUpdate.mock.calls[0][2]).toEqual({
				title: 'Show',
				year: undefined,
				role: 'episode',
				poster_url: undefined
			});
		});
	});

	describe('the results heading', () => {
		const heading = () => document.querySelector('.match-picker-count')!.textContent;

		it('names the search the results came from while another title is typed', async () => {
			show();
			await searchFor([cand()], 'Alien');
			await type(titleBox(), 'Heat');
			expect(heading()).toBe('1 result for Alien on OMDb');
		});

		it('keeps the provider the results came from after the picker changes', async () => {
			show();
			await searchFor([cand()], 'Alien');
			await fireEvent.change(screen.getByRole('combobox', { name: 'Search with' }), { target: { value: 'tmdb' } });
			expect(heading()).toBe('1 result for Alien on OMDb');
		});

		it('names the IMDb ID for a lookup by ID', async () => {
			mockDetail.mockResolvedValue({ candidates: [cand()] });
			show();
			await type(titleBox(), 'Alien');
			await type(screen.getByPlaceholderText('IMDb ID (tt...)'), 'tt0078748');
			await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
			await screen.findByRole('heading', { name: 'Picked' });
			expect(heading()).toBe('1 result for tt0078748');
		});
	});

	it('text typed while a save is on its way is still a change for the next one', async () => {
		const pending = deferred();
		mockUpdate.mockReturnValueOnce(pending.promise as never);
		show({ track: { title: 'T', role: 'main', edition: null } });
		await manual();
		await type(field('Edition'), 'A');
		await fireEvent.click(applyButton());
		await type(field('Edition'), 'AB');
		pending.resolve();
		await screen.findByText('Track title updated');
		await fireEvent.click(applyButton());
		await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(2));
		expect(mockUpdate.mock.calls[1][2]).toMatchObject({ edition: 'AB' });
	});

	it('a guest is offered no Use', async () => {
		setRole('guest');
		show();
		await searchFor([cand()]);
		expect(screen.queryByRole('button', { name: 'Use this match' })).toBeNull();
	});

	it('Edit before using saves the edited fields, the edition and, on a series track, the episode', async () => {
		show({ track: { role: 'episode', episode_number: 4, episode_name: 'Old' } });
		await searchFor([cand({ title: 'Show', kind: 'tv' })]);
		await fireEvent.click(screen.getByRole('button', { name: 'Edit before using' }));
		expect(editTitle().value).toBe('Show');
		expect(field('Episode').value).toBe('4');
		await type(editTitle(), ' Edited ');
		await type(field('Edition'), ' Extended ');
		await type(field('Episode'), '5');
		await type(field('Episode name'), ' New ');
		await fireEvent.click(useButton());
		await waitFor(() =>
			expect(mockUpdate).toHaveBeenCalledWith('job_1', 'trk_1', {
				title: 'Edited',
				year: 2021,
				role: 'episode',
				poster_url: undefined,
				edition: 'Extended',
				episode_number: 5,
				episode_name: 'New'
			})
		);
	});

	it('a movie track has no episode fields', async () => {
		show({ track: { role: 'main' } });
		await searchFor([cand()]);
		await fireEvent.click(screen.getByRole('button', { name: 'Edit before using' }));
		expect(field('Edition')).toBeInTheDocument();
		expect(screen.queryByLabelText('Episode')).toBeNull();
	});

	it('a blank edited title is refused', async () => {
		show();
		await searchFor([cand()]);
		await fireEvent.click(screen.getByRole('button', { name: 'Edit before using' }));
		await type(editTitle(), '  ');
		await fireEvent.click(useButton());
		expect(await screen.findByText('Title is required')).toBeInTheDocument();
		expect(mockUpdate).not.toHaveBeenCalled();
	});

	it('a blank edited title is refused on a series track too, with its typed episode unsent', async () => {
		show({ track: { role: 'episode' } });
		await searchFor([cand({ title: 'Show', kind: 'tv' })]);
		await fireEvent.click(screen.getByRole('button', { name: 'Edit before using' }));
		await type(editTitle(), '  ');
		await type(field('Episode'), '5');
		await fireEvent.click(useButton());
		expect(await screen.findByText('Title is required')).toBeInTheDocument();
		expect(mockUpdate).not.toHaveBeenCalled();
	});

	it('selecting another row closes the edit fields', async () => {
		show();
		await searchFor([cand({ title: 'One', provider_id: '1' }), cand({ title: 'Two', provider_id: '2' })]);
		await fireEvent.click(screen.getByRole('button', { name: 'Edit before using' }));
		expect(screen.getByLabelText('Edition')).toBeInTheDocument();
		await fireEvent.click(screen.getByRole('button', { name: /^Two/ }));
		await waitFor(() => expect(screen.queryByLabelText('Edition')).toBeNull());
	});

	it('offers Load more for a provider with a next page', async () => {
		show();
		mockSearch.mockResolvedValueOnce({ candidates: [cand({ title: 'One', provider_id: '1' })], has_more: true });
		await type(titleBox(), 'q');
		await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
		await screen.findByRole('heading', { name: 'One' });
		mockSearch.mockResolvedValueOnce({ candidates: [cand({ title: 'Two', provider_id: '2' })], has_more: false });
		await fireEvent.click(screen.getByRole('button', { name: 'Load more' }));
		await screen.findByText(/^2 results for q/);
		expect(mockSearch).toHaveBeenLastCalledWith('q', 'movie', 'omdb', 2);
	});
});

describe('TrackTitleSearch manual', () => {
	it.each([
		['the track title', { title: 'My Title', source_ref: 'x.mkv' }, 'My Title'],
		['the file name without its extension', { title: null, source_ref: 'title_02.mkv' }, 'title_02'],
		['nothing without a title or file', { title: null, source_ref: null as unknown as string }, ''],
		[
			'nothing on an untitled series track, which takes the show title',
			{ title: null, source_ref: '00334.mpls:2', role: 'episode' as const },
			''
		]
	])('starts the title on %s', async (_n, track, expected) => {
		show({ track });
		await manual();
		expect(field('Title').value).toBe(expected);
	});

	it("starts on the track's year and type, and a blank poster", async () => {
		show({ track: { year: 2023, role: 'episode' } });
		await manual();
		expect(field('Year').value).toBe('2023');
		expect((screen.getByLabelText('Type') as HTMLSelectElement).value).toBe('series');
		expect(field('Poster URL').value).toBe('');
		cleanup();
		show({ track: { year: null, role: 'main' } });
		await manual();
		expect(field('Year').value).toBe('');
		expect((screen.getByLabelText('Type') as HTMLSelectElement).value).toBe('movie');
	});

	it('Apply is disabled with a hint while the title is blank', async () => {
		show({ track: { title: null, source_ref: null as unknown as string } });
		await manual();
		expect(applyButton()).toBeDisabled();
		expect(screen.getByText('Add a title to apply.')).toBeInTheDocument();
		await type(field('Title'), 'T');
		expect(applyButton()).not.toBeDisabled();
		expect(screen.queryByText('Add a title to apply.')).toBeNull();
	});

	it('an episode typed on an untitled series track is saved without giving the track a title', async () => {
		show({ track: { title: null, source_ref: '00334.mpls:2', role: 'episode' } });
		await manual();
		expect(applyButton()).toBeDisabled();
		expect(screen.getByText('Add a title or change the episode to apply.')).toBeInTheDocument();
		await type(field('Episode'), '3');
		expect(screen.queryByText('Add a title or change the episode to apply.')).toBeNull();
		expect(applyButton()).not.toBeDisabled();
		await fireEvent.click(applyButton());
		await waitFor(() =>
			expect(mockUpdate).toHaveBeenCalledWith('job_1', 'trk_1', { episode_number: 3, episode_name: null })
		);
		// The episode is now the track's, and there is nothing left to send.
		await screen.findByText('Track title updated');
		expect(applyButton()).toBeDisabled();
	});

	it('an edition typed beside a blank title is not sent, and goes with the title once there is one', async () => {
		show({ track: { title: null, source_ref: '00334.mpls:2', role: 'episode' } });
		await manual();
		await type(field('Edition'), 'Extended');
		await type(field('Episode'), '3');
		await fireEvent.click(applyButton());
		await waitFor(() => expect(mockUpdate).toHaveBeenCalledOnce());
		expect(mockUpdate.mock.calls[0][2]).toEqual({ episode_number: 3, episode_name: null });
		await screen.findByText('Track title updated');
		await type(field('Title'), 'Show');
		await fireEvent.click(applyButton());
		await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(2));
		expect(mockUpdate.mock.calls[1][2]).toEqual({
			title: 'Show',
			year: undefined,
			role: 'episode',
			poster_url: undefined,
			edition: 'Extended'
		});
	});

	it('Apply saves the typed fields, and a typed blank edition clears the stored one', async () => {
		show({ track: { title: 'T', role: 'main', edition: 'Cut' } });
		await manual();
		await type(field('Year'), '1999');
		await type(field('Poster URL'), ' https://p/x.jpg ');
		await type(field('Edition'), '  ');
		await fireEvent.change(screen.getByLabelText('Type'), { target: { value: 'series' } });
		await fireEvent.click(applyButton());
		await waitFor(() =>
			expect(mockUpdate).toHaveBeenCalledWith('job_1', 'trk_1', {
				title: 'T',
				year: 1999,
				role: 'episode',
				poster_url: 'https://p/x.jpg',
				edition: null
			})
		);
	});

	it('a guest cannot Apply', async () => {
		setRole('guest');
		show({ track: { title: 'T' } });
		await manual();
		expect(applyButton()).toBeDisabled();
	});

	it('shows "Applying..." while the save is pending, then the outcome', async () => {
		const d = deferred();
		mockUpdate.mockReturnValue(d.promise as never);
		show({ track: { title: 'T' } });
		await manual();
		await fireEvent.click(applyButton());
		expect(applyButton()).toHaveTextContent('Applying...');
		expect(applyButton()).toBeDisabled();
		d.resolve();
		expect(await screen.findByText('Track title updated')).toBeInTheDocument();
	});

	it.each([
		['an Error', new Error('save broke'), 'save broke'],
		['anything else', 'nope', 'Update failed']
	])('a failed save shows the message for %s', async (_n, err, message) => {
		mockUpdate.mockRejectedValue(err);
		const onapply = vi.fn();
		show({ track: { title: 'T' }, onapply });
		await manual();
		await fireEvent.click(applyButton());
		expect(await screen.findByText(message)).toBeInTheDocument();
		expect(onapply).not.toHaveBeenCalled();
	});

	it('switching mode clears the outcome line; choosing the current mode does nothing', async () => {
		show({ track: { title: 'T' } });
		await manual();
		await fireEvent.click(applyButton());
		await screen.findByText('Track title updated');
		await manual();
		expect(screen.getByText('Track title updated')).toBeInTheDocument();
		await fireEvent.click(screen.getByRole('radio', { name: 'Match' }));
		expect(screen.queryByText('Track title updated')).toBeNull();
		expect(titleBox()).toBeInTheDocument();
	});
});

describe('TrackTitleSearch clear override', () => {
	it('shows Clear Override only when the track has a title', () => {
		show({ track: { title: null } });
		expect(screen.queryByRole('button', { name: 'Clear Override' })).toBeNull();
	});

	it('clears the title, says so, closes the results and calls onclear', async () => {
		const onclear = vi.fn();
		show({ track: { title: 'T' }, onclear });
		await searchFor([cand()]);
		await fireEvent.click(screen.getByRole('button', { name: 'Clear Override' }));
		expect(mockClear).toHaveBeenCalledWith('job_1', 'trk_1');
		expect(await screen.findByText('Reverted to job title')).toBeInTheDocument();
		expect(screen.queryByRole('heading', { name: 'Picked' })).toBeNull();
		expect(onclear).toHaveBeenCalledOnce();
	});

	it('drops a page that is still on its way', async () => {
		show({ track: { title: 'T' } });
		mockSearch.mockResolvedValueOnce({ candidates: [cand({ title: 'One', provider_id: '1' })], has_more: true });
		await type(titleBox(), 'q');
		await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
		await screen.findByRole('heading', { name: 'One' });
		const next = deferred<{ candidates: ProviderRecordView[]; has_more: boolean }>();
		mockSearch.mockReturnValueOnce(next.promise as never);
		await fireEvent.click(screen.getByRole('button', { name: 'Load more' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Clear Override' }));
		await screen.findByText('Reverted to job title');
		expect(screen.queryByText('One')).toBeNull();
		next.resolve({ candidates: [cand({ title: 'Two', provider_id: '2' })], has_more: true });
		await new Promise((r) => setTimeout(r, 20));
		expect(screen.queryByText('Two')).toBeNull();
		expect(screen.queryByText(/result/)).toBeNull();
		expect(screen.queryByRole('button', { name: /Load/ })).toBeNull();
	});

	it('shows "Clearing..." while pending', async () => {
		const d = deferred();
		mockClear.mockReturnValue(d.promise as never);
		show({ track: { title: 'T' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Clear Override' }));
		expect(screen.getByRole('button', { name: 'Clearing...' })).toBeDisabled();
		d.resolve();
		await screen.findByText('Reverted to job title');
	});

	it.each([
		['an Error', new Error('clear broke'), 'clear broke'],
		['anything else', 'nope', 'Clear failed']
	])('a failed clear shows the message for %s', async (_n, err, message) => {
		mockClear.mockRejectedValue(err);
		const onclear = vi.fn();
		show({ track: { title: 'T' }, onclear });
		await fireEvent.click(screen.getByRole('button', { name: 'Clear Override' }));
		expect(await screen.findByText(message)).toBeInTheDocument();
		expect(onclear).not.toHaveBeenCalled();
	});

	it('works without onapply or onclear', async () => {
		show({ track: { title: 'T' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Clear Override' }));
		await screen.findByText('Reverted to job title');
		await manual();
		await fireEvent.click(applyButton());
		expect(await screen.findByText('Track title updated')).toBeInTheDocument();
	});
});

describe('TrackTitleSearch styles', () => {
	it('Apply is the shared success button, with no success fill or warning ring of its own', () => {
		const source = readFileSync(resolve(__dirname, '../TrackTitleSearch.svelte'), 'utf8');
		expect(source).toMatch(/class="btn btn-success track-title-search-action-btn"/);
		const css = source.split('<style>')[1];
		expect(css).not.toMatch(/var\(--color-success\)/);
		expect(css).not.toMatch(/box-shadow/);
	});
});
