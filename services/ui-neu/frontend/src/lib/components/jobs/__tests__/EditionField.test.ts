import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent, waitFor } from '$lib/testing/render';
import { updateTrack } from '$lib/api/jobs';
import EditionField from '../EditionField.svelte';
import { canNameVersion, editionEdited } from '$lib/jobs/edition';
import { bladeRunnerTracks } from '../../../__fixtures__/version-sets';

vi.mock('$lib/api/jobs', () => ({ updateTrack: vi.fn() }));

beforeEach(() => {
	vi.mocked(updateTrack).mockResolvedValue({} as never);
});
afterEach(() => {
	cleanup();
	vi.clearAllMocks();
});

function show(edition: string | null, canEdit = true, edited = false) {
	const onsaved = vi.fn();
	renderComponent(EditionField, { props: { jobId: 'job_1', trackId: 'trk_1', edition, edited, canEdit, onsaved } });
	return onsaved;
}

describe('EditionField', () => {
	it('saves the typed name and tells the owner', async () => {
		const onsaved = show(null);
		await fireEvent.click(screen.getByRole('button', { name: 'Edit edition name' }));
		const input = screen.getByRole('textbox', { name: 'edition name' });
		await fireEvent.input(input, { target: { value: " Director's Cut " } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { edition: "Director's Cut" }));
		await waitFor(() => expect(onsaved).toHaveBeenCalled());
	});

	it('clears the name when the field is emptied', async () => {
		show('Theatrical');
		await fireEvent.click(screen.getByRole('button', { name: 'Edit edition name' }));
		const input = screen.getByRole('textbox', { name: 'edition name' });
		await fireEvent.input(input, { target: { value: '' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { revert_fields: ['edition'] }));
	});

	it('is read-only without edit rights', () => {
		show('Theatrical', false);
		expect(screen.queryByRole('button', { name: 'Edit edition name' })).toBeNull();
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
		const onsaved = show("Director's Cut", true, true);
		expect(screen.getByText('Edited')).toBeInTheDocument();
		await fireEvent.click(screen.getByRole('button', { name: "Revert to the disc's edition name" }));
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { revert_fields: ['edition'] }));
		await waitFor(() => expect(onsaved).toHaveBeenCalled());
	});

	it('clears the name with an empty edition', async () => {
		const onsaved = show('Theatrical');
		await fireEvent.click(screen.getByRole('button', { name: 'Clear edition name' }));
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { edition: '' }));
		await waitFor(() => expect(onsaved).toHaveBeenCalled());
	});

	it('shows a failed save and keeps the row', async () => {
		vi.mocked(updateTrack).mockRejectedValueOnce(new Error('boom'));
		show('Theatrical');
		await fireEvent.click(screen.getByRole('button', { name: 'Clear edition name' }));
		expect(await screen.findByText('boom')).toBeInTheDocument();
	});

	it('has no buttons without edit rights, and no Clear for an unnamed track', () => {
		show('Theatrical', false, true);
		expect(screen.getByText('Edited')).toBeInTheDocument();
		expect(screen.queryByRole('button')).toBeNull();
		cleanup();
		show(null);
		expect(screen.queryByRole('button', { name: 'Clear edition name' })).toBeNull();
	});
});

describe('canNameVersion', () => {
	it('is true for members of a version set, the pick included, and false for a lone title', () => {
		const tracks = bladeRunnerTracks();
		const named = tracks.filter((t) => canNameVersion(t, tracks));
		expect(named.length).toBeGreaterThan(1);
		expect(tracks.some((t) => !canNameVersion(t, tracks))).toBe(true);
		const pick = tracks.find((t) =>
			tracks.some((o) => o.title_class_ref === t.source_ref && o.title_class === 'angle')
		);
		expect(pick && canNameVersion(pick, tracks)).toBe(true);
	});
});

describe('editionEdited', () => {
	it('is true only when the operator owns the edition', () => {
		expect(editionEdited({ identity_provenance: { edition: 'manual' } })).toBe(true);
		expect(editionEdited({ identity_provenance: { edition: 'thediscdb' } })).toBe(false);
		expect(editionEdited({ identity_provenance: null })).toBe(false);
		expect(editionEdited({})).toBe(false);
	});
});
