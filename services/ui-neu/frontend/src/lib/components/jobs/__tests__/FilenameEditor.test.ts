// Open arm the coverage tool reports that is Svelte's: the field label `filename for track {trackIndex}`
// compiles to a `?? ''` on a number that is never nullish.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent, waitFor } from '$lib/testing/render';
import FilenameEditor from '../FilenameEditor.svelte';
import { updateTrack } from '$lib/api/jobs';

vi.mock('$lib/api/jobs', () => ({ updateTrack: vi.fn() }));

const NAME = 'Show - S01E01.mkv';

function show(over: Partial<{ custom: boolean; canEdit: boolean; onsaved: () => void }> = {}) {
	const onsaved = over.onsaved ?? vi.fn();
	renderComponent(FilenameEditor, {
		props: {
			jobId: 'job_1',
			trackId: 'trk_1',
			trackIndex: 1,
			name: NAME,
			custom: false,
			canEdit: true,
			...over,
			onsaved
		}
	});
	return onsaved;
}

async function open(over: Partial<{ custom: boolean }> = {}) {
	const onsaved = show(over);
	await fireEvent.click(screen.getByRole('button', { name: 'Edit filename for track 1' }));
	return { input: screen.getByRole('textbox', { name: 'filename for track 1' }) as HTMLInputElement, onsaved };
}

afterEach(() => {
	cleanup();
	vi.clearAllMocks();
});

describe('FilenameEditor', () => {
	it('opens on a click, prefilled with the name, and saves the typed one', async () => {
		vi.mocked(updateTrack).mockResolvedValue(undefined as never);
		const { input, onsaved } = await open();
		expect(input).toHaveValue(NAME);
		expect(screen.getByText(/Starts from the generated name/)).toBeInTheDocument();
		await fireEvent.input(input, { target: { value: '  My Cut.mkv ' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { custom_filename: 'My Cut.mkv' }));
		await waitFor(() => expect(onsaved).toHaveBeenCalled());
		await waitFor(() => expect(screen.queryByRole('textbox')).toBeNull());
	});

	it('"Use generated name" hands a saved custom name back to the automatic sources', async () => {
		vi.mocked(updateTrack).mockResolvedValue(undefined as never);
		await open({ custom: true });
		await fireEvent.click(screen.getByRole('button', { name: 'Use generated name' }));
		await waitFor(() =>
			expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { revert_fields: ['custom_filename'] })
		);
	});

	it('offers "Use generated name" only while a custom name is saved', async () => {
		await open({ custom: false });
		expect(screen.queryByRole('button', { name: 'Use generated name' })).toBeNull();
	});

	it('saves nothing when the name is left as it is', async () => {
		await open();
		await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
		expect(screen.queryByRole('textbox')).toBeNull();
		expect(updateTrack).not.toHaveBeenCalled();
	});

	it('cancels on Escape and on Cancel without saving, and does not save on blur', async () => {
		const { input } = await open();
		await fireEvent.input(input, { target: { value: 'Nope.mkv' } });
		await fireEvent.blur(input);
		expect(screen.getByRole('textbox')).toBeInTheDocument();
		await fireEvent.keyDown(input, { key: 'Escape' });
		expect(screen.queryByRole('textbox')).toBeNull();
		await fireEvent.click(screen.getByRole('button', { name: 'Edit filename for track 1' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
		expect(screen.queryByRole('textbox')).toBeNull();
		expect(updateTrack).not.toHaveBeenCalled();
	});

	it('shows a failed save and keeps the editor open', async () => {
		vi.mocked(updateTrack).mockRejectedValueOnce(new Error('boom'));
		const { input } = await open();
		await fireEvent.input(input, { target: { value: 'x.mkv' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		expect(await screen.findByText('boom')).toBeInTheDocument();
		expect(screen.getByRole('textbox', { name: 'filename for track 1' })).toBeInTheDocument();
	});

	it('is the plain name without edit rights', () => {
		show({ canEdit: false });
		expect(screen.queryByRole('button')).toBeNull();
		expect(screen.getByText(NAME)).toHaveClass('mono');
	});
});
