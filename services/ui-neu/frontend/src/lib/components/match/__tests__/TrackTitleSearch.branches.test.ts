import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor } from '$lib/testing/render';
import type { MediaType, TrackView } from '$lib/types/api.gen';
import TrackTitleSearch from '../TrackTitleSearch.svelte';
import { createTrack } from '../../../__fixtures__/job';

// Branch pins for TrackTitleSearch, beside TrackTitleSearch.test.ts. Every
// branch of the component's own code is covered. The coverage tool still
// reports one open arm that is Svelte's: the heading's `{track.index}` compiles
// to `(...) ?? ''`, and a track's index is a required number.

vi.mock('$lib/api/jobs', () => ({
	clearTrackTitle: vi.fn(),
	updateTrack: vi.fn()
}));

import { clearTrackTitle, updateTrack } from '$lib/api/jobs';
const mockClear = vi.mocked(clearTrackTitle);
const mockUpdateTrack = vi.mocked(updateTrack);

beforeEach(() => {
	mockClear.mockReset();
	mockClear.mockResolvedValue(undefined as never);
	mockUpdateTrack.mockReset();
	mockUpdateTrack.mockResolvedValue(undefined as never);
});

afterEach(() => {
	cleanup();
});

// ---- fixtures and helpers ---------------------------------------------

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

const field = (label: string) => screen.getByLabelText(label) as HTMLInputElement;

async function type(el: HTMLElement, value: string) {
	await fireEvent.input(el, { target: { value } });
}

const saveButton = () => screen.getByRole('button', { name: /^(Save options|Saving\.\.\.)$/ }) as HTMLButtonElement;
const clearButton = () =>
	screen.getByRole('button', { name: /^(Clear Override|Clearing\.\.\.)$/ }) as HTMLButtonElement;

// ---- seeding ----------------------------------------------------------

describe('TrackTitleSearch seeding', () => {
	it('seeds the custom filename, episode number and episode name', () => {
		show({
			track: { year: 1999, custom_filename: 'Cut.mkv', episode_number: 4, episode_name: 'Pilot', role: 'episode' }
		});
		expect(field('Custom filename').value).toBe('Cut.mkv');
		expect(field('Episode').value).toBe('4');
		expect(field('Episode name').value).toBe('Pilot');
	});

	it('seeds empty strings when filename, episode number and episode name are null', () => {
		show({
			track: { year: null, custom_filename: null, episode_number: null, episode_name: null, role: 'episode' }
		});
		expect(field('Custom filename').value).toBe('');
		expect(field('Episode').value).toBe('');
		expect(field('Episode name').value).toBe('');
	});

	it.each([
		['shows', { role: 'episode' as const }, 'movie' as MediaType | null, true],
		['shows', { role: null }, 'tv' as MediaType | null, true],
		['hides', { role: 'main' as const }, 'tv' as MediaType | null, false],
		['hides', { role: null }, null, false]
	])('%s the episode inputs for role %j on media type %s', (_w, track, mediaType, visible) => {
		show({ track, mediaType });
		expect(screen.queryByLabelText('Episode') !== null).toBe(visible);
		expect(screen.queryByLabelText('Episode name') !== null).toBe(visible);
	});
});

// ---- header -----------------------------------------------------------

describe('TrackTitleSearch header', () => {
	it('shows the Track <index> Title Override heading', () => {
		show({ track: { index: 3 } });
		expect(screen.getByRole('heading', { name: 'Track 3 Title Override' })).toBeInTheDocument();
	});

	it('shows Clear Override only when the track has a title', () => {
		show({ track: { title: 'Has One' } });
		expect(screen.getByText('Clear Override')).toBeInTheDocument();
		cleanup();
		show({ track: { title: null } });
		expect(screen.queryByText('Clear Override')).toBeNull();
	});

	it('shows Close only when onclose is passed and calls it', async () => {
		show();
		expect(screen.queryByTitle('Close')).toBeNull();
		cleanup();
		const onclose = vi.fn();
		show({ onclose });
		await fireEvent.click(screen.getByTitle('Close'));
		expect(onclose).toHaveBeenCalledTimes(1);
	});
});

// ---- save options -----------------------------------------------------

describe('TrackTitleSearch save options', () => {
	it('sends the trimmed custom filename, or null when blank, and no episode keys on a non-series track', async () => {
		show({ track: { id: 'trk_2', role: 'main' } });
		await type(field('Custom filename'), '  Cut.mkv  ');
		await fireEvent.click(saveButton());
		await waitFor(() => expect(mockUpdateTrack).toHaveBeenCalledTimes(1));
		expect(mockUpdateTrack.mock.calls[0]).toStrictEqual(['job_1', 'trk_2', { custom_filename: 'Cut.mkv' }]);
		await type(field('Custom filename'), '   ');
		await fireEvent.click(saveButton());
		await waitFor(() => expect(mockUpdateTrack).toHaveBeenCalledTimes(2));
		expect(mockUpdateTrack.mock.calls[1]).toStrictEqual(['job_1', 'trk_2', { custom_filename: null }]);
	});

	it('sends the episode number and trimmed episode name on a series track', async () => {
		show({ track: { id: 'trk_2', role: 'episode' } });
		await type(field('Custom filename'), 'F');
		await type(field('Episode'), ' 4 ');
		await type(field('Episode name'), '  The One  ');
		await fireEvent.click(saveButton());
		await waitFor(() => expect(mockUpdateTrack).toHaveBeenCalledTimes(1));
		expect(mockUpdateTrack.mock.calls[0]).toStrictEqual([
			'job_1',
			'trk_2',
			{ custom_filename: 'F', episode_number: 4, episode_name: 'The One' }
		]);
	});

	it.each([
		['blank', ''],
		['not a number', 'abc']
	])('sends a null episode number and episode name when they are %s', async (_n, value) => {
		show({ track: { id: 'trk_2', role: 'episode' } });
		await type(field('Episode'), value);
		await type(field('Episode name'), '   ');
		await fireEvent.click(saveButton());
		await waitFor(() => expect(mockUpdateTrack).toHaveBeenCalledTimes(1));
		expect(mockUpdateTrack.mock.calls[0]).toStrictEqual([
			'job_1',
			'trk_2',
			{ custom_filename: null, episode_number: null, episode_name: null }
		]);
	});

	it('shows "Saving..." and disables the button while pending', async () => {
		show();
		const d = deferred();
		mockUpdateTrack.mockReturnValue(d.promise as never);
		await fireEvent.click(saveButton());
		await waitFor(() => expect(saveButton()).toHaveTextContent('Saving...'));
		expect(saveButton()).toBeDisabled();
		d.resolve();
		await waitFor(() => expect(saveButton()).toHaveTextContent('Save options'));
	});

	it('shows the outcome line', async () => {
		const onapply = vi.fn();
		show({ onapply });
		await fireEvent.click(saveButton());
		expect(await screen.findByText('Track options saved')).toHaveAttribute('data-tone', 'success');
		expect(onapply).toHaveBeenCalledTimes(1);
		mockUpdateTrack.mockRejectedValue(new Error('save failure'));
		await fireEvent.click(saveButton());
		expect(await screen.findByText('save failure')).toHaveAttribute('data-tone', 'error');
	});

	it.each([
		['the Error message', new Error('save broke'), 'save broke'],
		['"Save failed" for a non-Error', 'boom', 'Save failed']
	])('shows %s on failure and does not call onapply', async (_n, err, shown) => {
		const onapply = vi.fn();
		show({ onapply });
		mockUpdateTrack.mockRejectedValue(err);
		await fireEvent.click(saveButton());
		expect(await screen.findByText(shown)).toBeInTheDocument();
		expect(onapply).not.toHaveBeenCalled();
	});
});

// ---- clear override ---------------------------------------------------

describe('TrackTitleSearch clear override', () => {
	it('calls clearTrackTitle with the job and track ids', async () => {
		show({ track: { id: 'trk_9', title: 'Old' } });
		await fireEvent.click(clearButton());
		await waitFor(() => expect(mockClear).toHaveBeenCalledWith('job_1', 'trk_9'));
	});

	it('shows "Clearing..." and disables the button while pending', async () => {
		show({ track: { title: 'Old' } });
		const d = deferred();
		mockClear.mockReturnValue(d.promise as never);
		await fireEvent.click(clearButton());
		await waitFor(() => expect(clearButton()).toHaveTextContent('Clearing...'));
		expect(clearButton()).toBeDisabled();
		d.resolve();
		await waitFor(() => expect(clearButton()).toHaveTextContent('Clear Override'));
	});

	it('calls onclear on success', async () => {
		const onclear = vi.fn();
		show({ track: { title: 'Old' }, onclear });
		await fireEvent.click(clearButton());
		await waitFor(() => expect(onclear).toHaveBeenCalledTimes(1));
		expect(await screen.findByText('Reverted to job title')).toHaveAttribute('data-tone', 'success');
	});

	it('succeeds without error when onclear is not passed', async () => {
		show({ track: { title: 'Old' } });
		await fireEvent.click(clearButton());
		expect(await screen.findByText('Reverted to job title')).toBeInTheDocument();
	});

	it.each([
		['the Error message', new Error('clear broke'), 'clear broke'],
		['"Clear failed" for a non-Error', 'boom', 'Clear failed']
	])('shows %s on failure', async (_n, err, shown) => {
		const onclear = vi.fn();
		show({ track: { title: 'Old' }, onclear });
		mockClear.mockRejectedValue(err);
		await fireEvent.click(clearButton());
		expect(await screen.findByText(shown)).toBeInTheDocument();
		expect(onclear).not.toHaveBeenCalled();
	});
});
