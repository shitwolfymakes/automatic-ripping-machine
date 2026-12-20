import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent, waitFor } from '$lib/testing/render';
import { updateTrack } from '$lib/api/jobs';
import EditionField from '../EditionField.svelte';
import { editionEdited } from '$lib/jobs/edition';

vi.mock('$lib/api/jobs', () => ({ updateTrack: vi.fn() }));

beforeEach(() => {
	vi.mocked(updateTrack).mockResolvedValue({} as never);
});
afterEach(() => {
	cleanup();
	vi.clearAllMocks();
});

function show(edition: string | null, canEdit = true, withCallback = true, edited = false) {
	const onsaved = vi.fn();
	renderComponent(EditionField, {
		props: { jobId: 'job_1', trackId: 'trk_1', edition, edited, canEdit, onsaved: withCallback ? onsaved : undefined }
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

describe('EditionField, the edition row', () => {
	it('labels the row and offers only Clear for a name the disc gave', () => {
		show('Theatrical');
		expect(screen.getByText('Edition')).toBeInTheDocument();
		expect(screen.queryByText('Edited')).toBeNull();
		expect(screen.queryByRole('button', { name: "Revert to the disc's edition name" })).toBeNull();
		expect(screen.getByRole('button', { name: 'Clear edition name' })).toBeInTheDocument();
	});

	it('tags an operator edit and reverts it to the disc name', async () => {
		const onsaved = show("Director's Cut", true, true, true);
		expect(screen.getByText('Edited')).toBeInTheDocument();
		await fireEvent.click(screen.getByRole('button', { name: "Revert to the disc's edition name" }));
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { revert_fields: ['edition'] }));
		await waitFor(() => expect(onsaved).toHaveBeenCalled());
	});

	it('clears the name with an empty edition, which wins over the disc name', async () => {
		const onsaved = show('Theatrical');
		await fireEvent.click(screen.getByRole('button', { name: 'Clear edition name' }));
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { edition: '' }));
		await waitFor(() => expect(onsaved).toHaveBeenCalled());
	});

	it('clears without an owner callback', async () => {
		show('Theatrical', true, false);
		await fireEvent.click(screen.getByRole('button', { name: 'Clear edition name' }));
		await waitFor(() => expect(updateTrack).toHaveBeenCalledTimes(1));
	});

	it('shows a failed save and keeps the row', async () => {
		vi.mocked(updateTrack).mockRejectedValueOnce(new Error('boom'));
		show('Theatrical');
		await fireEvent.click(screen.getByRole('button', { name: 'Clear edition name' }));
		expect(await screen.findByText('boom')).toBeInTheDocument();
	});

	it('has no buttons without edit rights, and no Clear for an unnamed track', () => {
		show('Theatrical', false, true, true);
		expect(screen.getByText('Edited')).toBeInTheDocument();
		expect(screen.queryByRole('button')).toBeNull();
		cleanup();
		show(null);
		expect(screen.queryByRole('button', { name: 'Clear edition name' })).toBeNull();
	});
});

describe('editionEdited', () => {
	it('is true only when the operator owns the edition', () => {
		expect(editionEdited({ identity_provenance: { edition: 'manual' } })).toBe(true);
		expect(editionEdited({ identity_provenance: { edition: 'thediscdb' } })).toBe(false);
		expect(editionEdited({ identity_provenance: null })).toBe(false);
		expect(editionEdited({})).toBe(false);
		expect(editionEdited(undefined)).toBe(false);
	});
});
