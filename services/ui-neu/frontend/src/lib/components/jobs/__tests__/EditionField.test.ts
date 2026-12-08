import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent, waitFor } from '$lib/testing/render';
import { updateTrack } from '$lib/api/jobs';
import EditionField from '../EditionField.svelte';

vi.mock('$lib/api/jobs', () => ({ updateTrack: vi.fn() }));

beforeEach(() => {
	vi.mocked(updateTrack).mockResolvedValue({} as never);
});
afterEach(() => {
	cleanup();
	vi.clearAllMocks();
});

function show(edition: string | null, canEdit = true, withCallback = true) {
	const onsaved = vi.fn();
	renderComponent(EditionField, {
		props: { jobId: 'job_1', trackId: 'trk_1', edition, canEdit, onsaved: withCallback ? onsaved : undefined }
	});
	return onsaved;
}

async function type(value: string) {
	await fireEvent.click(screen.getByRole('button', { name: 'Edit Edition name' }));
	const input = screen.getByRole('textbox', { name: 'Edition name' });
	await fireEvent.input(input, { target: { value } });
	await fireEvent.keyDown(input, { key: 'Enter' });
}

describe('EditionField', () => {
	it('saves the typed name and tells the owner', async () => {
		const onsaved = show(null);
		await type(" Director's Cut ");
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { edition: "Director's Cut" }));
		await waitFor(() => expect(onsaved).toHaveBeenCalled());
	});

	it('clears the name when the field is emptied', async () => {
		show('Theatrical');
		await type('');
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { revert_fields: ['edition'] }));
	});

	it('saves without an owner callback', async () => {
		show(null, true, false);
		await type('Theatrical');
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { edition: 'Theatrical' }));
	});

	it('is read-only without edit rights', () => {
		show('Theatrical', false);
		expect(screen.queryByRole('button', { name: 'Edit Edition name' })).toBeNull();
		expect(screen.getByText('Theatrical')).toBeInTheDocument();
	});
});
