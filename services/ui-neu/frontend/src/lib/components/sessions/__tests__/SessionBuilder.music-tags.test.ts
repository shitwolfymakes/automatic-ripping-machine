import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor } from '$lib/testing/render';
vi.mock('$lib/api/sessions', () => ({
	createSession: vi.fn(),
	updateSession: vi.fn(),
	previewTemplate: vi.fn().mockResolvedValue({ expansion: 'p' })
}));
import { createSession, updateSession, previewTemplate } from '$lib/api/sessions';
import SessionBuilder from './SessionBuilderHarness.svelte';
import { ALL_MUSIC_TAGS } from '$lib/sessions/music-tags';

// The Music file tags field and the cover size: shown for a music session
// that encodes, saved with it, and left out of every other session's request.
// The coverage tool reports one open branch on each of the Minimal genre
// usage's, the Max genres', the cover size's and the cover file size limit's
// `<option value={option.value}>`, which is Svelte's, not the component's: it
// compiles the attribute to `(option.__value = option.value) ?? ''`, and no
// value is ever null.

const preset = (id: string, mt: string) => ({ id, name: `preset ${id}`, media_type: mt }) as any;
const props = (over = {}) => ({
	session: null,
	ripPresets: [preset('r-movie', 'movie'), preset('r-music', 'music')],
	transcodePresets: [preset('t-movie', 'movie'), preset('t-flac', 'music')],
	oncreaterip: vi.fn(),
	oncreatetranscode: vi.fn(),
	onsaved: vi.fn(),
	...over
});

const musicSession = (over = {}) =>
	({
		id: 'ses-music',
		name: 'FLAC, no cover',
		media_type: 'music',
		is_builtin: false,
		rip_preset_id: 'r-music',
		transcode_preset_id: 't-flac',
		output_path_template: '{artist}/{album}/{track}.{ext}',
		overrides_json: null,
		music_tag_fields: ['artist', 'title', 'genre', 'cover'],
		music_cover_size: '1200',
		music_cover_max_size: '5mb',
		music_genre_limit: '3',
		music_genre_min_usage: 60,
		...over
	}) as any;

const box = (name: string) => screen.getByRole('checkbox', { name }) as HTMLInputElement;
const tagsField = () => screen.queryByTestId('sb-music-tags');
const sizeSelect = () => screen.queryByLabelText(/^cover art size/i) as HTMLSelectElement | null;
const maxSizeSelect = () => screen.queryByLabelText(/^max cover file size/i) as HTMLSelectElement | null;
const genreLimitSelect = () => screen.queryByLabelText(/^max genres/i) as HTMLSelectElement | null;
const minUsageSelect = () => screen.queryByLabelText(/^minimal genre usage/i) as HTMLSelectElement | null;
const submit = () => fireEvent.click(screen.getByRole('button', { name: /^save$/i }));

beforeEach(() => {
	vi.mocked(createSession).mockReset();
	vi.mocked(updateSession).mockReset();
	vi.mocked(previewTemplate).mockResolvedValue({ expansion: 'p' } as any);
});

afterEach(cleanup);

describe('SessionBuilder music file tags', () => {
	it('shows the session choice and saves what is ticked', async () => {
		vi.mocked(updateSession).mockResolvedValue(musicSession());
		renderComponent(SessionBuilder, props({ session: musicSession() }));

		expect(screen.getByRole('group', { name: 'Music file tags' })).toHaveAttribute(
			'aria-describedby',
			'sb-music-tags-help'
		);
		expect(box('Artist').checked).toBe(true);
		expect(box('Album').checked).toBe(false);
		await fireEvent.click(box('Cover art'));
		await fireEvent.click(box('Album'));
		await submit();

		await waitFor(() =>
			expect(updateSession).toHaveBeenCalledWith(
				'ses-music',
				expect.objectContaining({ music_tag_fields: ['artist', 'album', 'title', 'genre'] })
			)
		);
	});

	it('offers every tag, ticked, on a new music session and creates it with them', async () => {
		vi.mocked(createSession).mockResolvedValue(musicSession());
		renderComponent(SessionBuilder, props());
		expect(tagsField()).toBeNull();

		await fireEvent.click(screen.getByRole('button', { name: 'Music' }));
		await fireEvent.input(screen.getByLabelText(/session name/i), { target: { value: 'Music' } });
		await fireEvent.change(screen.getByLabelText(/^rip preset/i), { target: { value: 'r-music' } });
		await fireEvent.change(screen.getByLabelText(/^transcode preset/i), { target: { value: 't-flac' } });
		await fireEvent.input(screen.getByLabelText(/^output path/i), { target: { value: '{album}/{track}.{ext}' } });

		expect(tagsField()).not.toBeNull();
		for (const el of screen.getAllByRole('checkbox')) expect((el as HTMLInputElement).checked).toBe(true);
		await submit();

		await waitFor(() =>
			expect(createSession).toHaveBeenCalledWith(
				expect.objectContaining({ media_type: 'music', music_tag_fields: [...ALL_MUSIC_TAGS] })
			)
		);
	});

	it('hides the field for a rip-only music session, which writes no tags', () => {
		renderComponent(SessionBuilder, props({ session: musicSession({ transcode_preset_id: null }) }));
		expect(tagsField()).toBeNull();
	});

	it('hides the field for a movie session and sends no tags with it', async () => {
		const movie = musicSession({
			id: 'ses-movie',
			media_type: 'movie',
			rip_preset_id: 'r-movie',
			transcode_preset_id: 't-movie',
			output_path_template: '{title}.{ext}'
		});
		vi.mocked(updateSession).mockResolvedValue(movie);
		renderComponent(SessionBuilder, props({ session: movie }));

		expect(tagsField()).toBeNull();
		await submit();

		await waitFor(() => expect(updateSession).toHaveBeenCalledOnce());
		expect(vi.mocked(updateSession).mock.calls[0][1]).not.toHaveProperty('music_tag_fields');
	});

	it('locks the checkboxes on a built-in session', () => {
		renderComponent(SessionBuilder, props({ session: musicSession({ is_builtin: true }) }));
		for (const el of screen.getAllByRole('checkbox')) expect(el).toBeDisabled();
	});

	it('shows the session cover size and saves the one chosen', async () => {
		vi.mocked(updateSession).mockResolvedValue(musicSession());
		renderComponent(SessionBuilder, props({ session: musicSession() }));

		expect(sizeSelect()?.value).toBe('1200');
		expect(sizeSelect()).toHaveAttribute('aria-describedby', 'sb-cover-size-help');
		await fireEvent.change(sizeSelect() as HTMLSelectElement, { target: { value: 'source' } });
		await submit();

		await waitFor(() =>
			expect(updateSession).toHaveBeenCalledWith('ses-music', expect.objectContaining({ music_cover_size: 'source' }))
		);
	});

	it('hides the cover size once Cover art is unticked, and shows it again when ticked', async () => {
		renderComponent(SessionBuilder, props({ session: musicSession() }));
		await fireEvent.click(box('Cover art'));
		expect(sizeSelect()).toBeNull();
		await fireEvent.click(box('Cover art'));
		expect(sizeSelect()?.value).toBe('1200');
	});

	it('starts a new music session at 500 px', async () => {
		vi.mocked(createSession).mockResolvedValue(musicSession());
		renderComponent(SessionBuilder, props());
		await fireEvent.click(screen.getByRole('button', { name: 'Music' }));
		await fireEvent.change(screen.getByLabelText(/^transcode preset/i), { target: { value: 't-flac' } });
		expect(sizeSelect()?.value).toBe('500');
	});

	it('locks the cover size on a built-in session', () => {
		renderComponent(SessionBuilder, props({ session: musicSession({ is_builtin: true }) }));
		expect(sizeSelect()).toBeDisabled();
	});

	it('shows the session cover file size limit and saves the one chosen', async () => {
		vi.mocked(updateSession).mockResolvedValue(musicSession());
		renderComponent(SessionBuilder, props({ session: musicSession() }));

		expect(maxSizeSelect()?.value).toBe('5mb');
		expect(maxSizeSelect()).toHaveAttribute('aria-describedby', 'sb-cover-max-size-help');
		await fireEvent.change(maxSizeSelect() as HTMLSelectElement, { target: { value: 'unlimited' } });
		await submit();

		await waitFor(() =>
			expect(updateSession).toHaveBeenCalledWith(
				'ses-music',
				expect.objectContaining({ music_cover_max_size: 'unlimited' })
			)
		);
	});

	it('hides the cover file size limit with the cover size when Cover art is unticked', async () => {
		renderComponent(SessionBuilder, props({ session: musicSession() }));
		await fireEvent.click(box('Cover art'));
		expect(maxSizeSelect()).toBeNull();
		await fireEvent.click(box('Cover art'));
		expect(maxSizeSelect()?.value).toBe('5mb');
	});

	it('starts a new music session at 2 MB', async () => {
		renderComponent(SessionBuilder, props());
		await fireEvent.click(screen.getByRole('button', { name: 'Music' }));
		await fireEvent.change(screen.getByLabelText(/^transcode preset/i), { target: { value: 't-flac' } });
		expect(maxSizeSelect()?.value).toBe('2mb');
	});

	it('locks the cover file size limit on a built-in session', () => {
		renderComponent(SessionBuilder, props({ session: musicSession({ is_builtin: true }) }));
		expect(maxSizeSelect()).toBeDisabled();
	});

	it('shows the session genre count and saves the one chosen', async () => {
		vi.mocked(updateSession).mockResolvedValue(musicSession());
		renderComponent(SessionBuilder, props({ session: musicSession() }));

		expect(genreLimitSelect()?.value).toBe('3');
		expect(genreLimitSelect()).toHaveAttribute('aria-describedby', 'sb-genre-limit-help');
		await fireEvent.change(genreLimitSelect() as HTMLSelectElement, { target: { value: 'unlimited' } });
		await submit();

		await waitFor(() =>
			expect(updateSession).toHaveBeenCalledWith(
				'ses-music',
				expect.objectContaining({ music_genre_limit: 'unlimited' })
			)
		);
	});

	it('hides the genre count once Genre is unticked, and shows it again when ticked', async () => {
		renderComponent(SessionBuilder, props({ session: musicSession() }));
		await fireEvent.click(box('Genre'));
		expect(genreLimitSelect()).toBeNull();
		await fireEvent.click(box('Genre'));
		expect(genreLimitSelect()?.value).toBe('3');
	});

	it('starts a new music session at 5 genres', async () => {
		renderComponent(SessionBuilder, props());
		await fireEvent.click(screen.getByRole('button', { name: 'Music' }));
		await fireEvent.change(screen.getByLabelText(/^transcode preset/i), { target: { value: 't-flac' } });
		expect(genreLimitSelect()?.value).toBe('5');
	});

	it('locks the genre count on a built-in session', () => {
		renderComponent(SessionBuilder, props({ session: musicSession({ is_builtin: true }) }));
		expect(genreLimitSelect()).toBeDisabled();
	});

	it('shows the session minimal genre usage and saves the one chosen', async () => {
		vi.mocked(updateSession).mockResolvedValue(musicSession());
		renderComponent(SessionBuilder, props({ session: musicSession() }));

		expect(minUsageSelect()?.value).toBe('60');
		expect(minUsageSelect()).toHaveAttribute('aria-describedby', 'sb-genre-min-usage-help');
		await fireEvent.change(minUsageSelect() as HTMLSelectElement, { target: { value: '0' } });
		await submit();

		await waitFor(() =>
			expect(updateSession).toHaveBeenCalledWith('ses-music', expect.objectContaining({ music_genre_min_usage: 0 }))
		);
	});

	it('shows a minimal genre usage that is not a step', () => {
		renderComponent(SessionBuilder, props({ session: musicSession({ music_genre_min_usage: 73 }) }));
		expect(minUsageSelect()?.value).toBe('73');
	});

	it('hides the minimal genre usage once Genre is unticked', async () => {
		renderComponent(SessionBuilder, props({ session: musicSession() }));
		await fireEvent.click(box('Genre'));
		expect(minUsageSelect()).toBeNull();
	});

	it('starts a new music session at 90%', async () => {
		renderComponent(SessionBuilder, props());
		await fireEvent.click(screen.getByRole('button', { name: 'Music' }));
		await fireEvent.change(screen.getByLabelText(/^transcode preset/i), { target: { value: 't-flac' } });
		expect(minUsageSelect()?.value).toBe('90');
	});

	it('locks the minimal genre usage on a built-in session', () => {
		renderComponent(SessionBuilder, props({ session: musicSession({ is_builtin: true }) }));
		expect(minUsageSelect()).toBeDisabled();
	});
});
