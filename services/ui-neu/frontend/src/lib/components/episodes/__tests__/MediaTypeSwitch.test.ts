// The Movie/TV switch: a plain change saves at once; a change to Movie that would drop hand-set
// episodes asks first; a failed save is shown.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent, waitFor } from '$lib/testing/render';
import { setJobMediaType } from '$lib/api/jobs';
import MediaTypeSwitch from '../MediaTypeSwitch.svelte';
import { createJob } from '../../../__fixtures__/job';

vi.mock('$lib/api/jobs', () => ({ setJobMediaType: vi.fn() }));

function show(mediaType: 'movie' | 'tv', handSetCount: number) {
	const onchanged = vi.fn();
	renderComponent(MediaTypeSwitch, {
		props: { job: createJob({ id: 'job_1', media_type: mediaType }), handSetCount, onchanged }
	});
	return onchanged;
}

afterEach(() => {
	cleanup();
	vi.clearAllMocks();
});

describe('MediaTypeSwitch', () => {
	it('saves a change to TV at once and reports it', async () => {
		vi.mocked(setJobMediaType).mockResolvedValue({} as never);
		const onchanged = show('movie', 3);
		await fireEvent.click(screen.getByRole('radio', { name: 'TV' }));
		await waitFor(() => expect(setJobMediaType).toHaveBeenCalledWith('job_1', 'tv'));
		expect(onchanged).toHaveBeenCalledWith('tv');
		expect(screen.queryByRole('dialog')).toBeNull();
	});

	it('saves a change to Movie at once when no episode was set by hand', async () => {
		vi.mocked(setJobMediaType).mockResolvedValue({} as never);
		const onchanged = show('tv', 0);
		await fireEvent.click(screen.getByRole('radio', { name: 'Movie' }));
		await waitFor(() => expect(onchanged).toHaveBeenCalledWith('movie'));
		expect(screen.queryByRole('dialog')).toBeNull();
	});

	it('asks before a change to Movie drops hand-set episodes, counting them, and saves on confirm', async () => {
		vi.mocked(setJobMediaType).mockResolvedValue({} as never);
		const onchanged = show('tv', 2);
		await fireEvent.click(screen.getByRole('radio', { name: 'Movie' }));
		expect(screen.getByRole('dialog')).toHaveTextContent(
			'2 tracks have episodes you set by hand. Switch to Movie anyway?'
		);
		expect(setJobMediaType).not.toHaveBeenCalled();
		await fireEvent.click(screen.getByRole('button', { name: 'Switch to Movie' }));
		await waitFor(() => expect(setJobMediaType).toHaveBeenCalledWith('job_1', 'movie'));
		expect(onchanged).toHaveBeenCalledWith('movie');
		await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
	});

	it('words one hand-set track in the singular, and Cancel keeps the type', async () => {
		const onchanged = show('tv', 1);
		await fireEvent.click(screen.getByRole('radio', { name: 'Movie' }));
		expect(screen.getByRole('dialog')).toHaveTextContent('1 track has episodes you set by hand.');
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
		await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
		expect(setJobMediaType).not.toHaveBeenCalled();
		expect(onchanged).not.toHaveBeenCalled();
	});

	it('shows a failed save and reports nothing', async () => {
		vi.mocked(setJobMediaType).mockRejectedValue(new Error('offline'));
		const onchanged = show('movie', 0);
		await fireEvent.click(screen.getByRole('radio', { name: 'TV' }));
		expect(await screen.findByRole('alert')).toHaveTextContent('offline');
		expect(onchanged).not.toHaveBeenCalled();
	});
});
