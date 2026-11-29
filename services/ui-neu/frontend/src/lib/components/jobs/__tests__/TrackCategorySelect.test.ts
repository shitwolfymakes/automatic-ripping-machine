import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent, waitFor } from '$lib/testing/render';
import { updateTrack } from '$lib/api/jobs';
import TrackCategorySelect from '../TrackCategorySelect.svelte';
import { createTrack } from '$lib/__fixtures__/job';
import type { TrackView } from '$lib/types/api.gen';

vi.mock('$lib/api/jobs', () => ({ updateTrack: vi.fn() }));

beforeEach(() => {
	vi.mocked(updateTrack).mockResolvedValue({} as never);
});
afterEach(() => {
	cleanup();
	vi.clearAllMocks();
});

const track = (o: Partial<TrackView> = {}): TrackView =>
	createTrack({ id: 'trk_1', index: 1, role: null, category: 'extra', identity_provenance: null, ...o });

function show(t: TrackView, isTv = false) {
	const onsaved = vi.fn();
	renderComponent(TrackCategorySelect, { props: { jobId: 'job_1', track: t, isTv, onsaved } });
	return { onsaved, select: screen.getByRole('combobox', { name: 'Category for track 1' }) as HTMLSelectElement };
}

describe('TrackCategorySelect', () => {
	it('offers Auto with the effective category, then the film kinds', () => {
		const { select } = show(track());
		expect([...select.options].map((o) => o.text)).toEqual([
			'Auto (Extra)',
			'Main feature',
			'Trailer',
			'Featurette',
			'Deleted scene',
			'Behind the scenes',
			'Interview',
			'Short',
			'Extra'
		]);
		expect(select.value).toBe('auto');
	});

	it('offers Episode in place of Main feature on a TV show', () => {
		const { select } = show(track({ category: 'episode' }), true);
		const labels = [...select.options].map((o) => o.text);
		expect(labels[0]).toBe('Auto (Episode)');
		expect(labels).toContain('Episode');
		expect(labels).not.toContain('Main feature');
	});

	it('shows a manual pick as selected, not Auto', () => {
		const { select } = show(track({ role: 'trailer', category: 'trailer', identity_provenance: { role: 'manual' } }));
		expect(select.value).toBe('trailer');
	});

	it('shows a role an automatic source set as Auto', () => {
		const { select } = show(
			track({ role: 'trailer', category: 'trailer', identity_provenance: { role: 'thediscdb' } })
		);
		expect(select.value).toBe('auto');
		expect(select.options[0].text).toBe('Auto (Trailer)');
	});

	it('sends the role edit for a pick and tells the owner', async () => {
		const { select, onsaved } = show(track());
		await fireEvent.change(select, { target: { value: 'featurette' } });
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { role: 'featurette' }));
		await waitFor(() => expect(onsaved).toHaveBeenCalled());
	});

	it('reverts the manual role when Auto is picked', async () => {
		const { select } = show(track({ role: 'trailer', category: 'trailer', identity_provenance: { role: 'manual' } }));
		await fireEvent.change(select, { target: { value: 'auto' } });
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { revert_fields: ['role'] }));
	});

	it('reports a failed save and puts the old choice back', async () => {
		vi.mocked(updateTrack).mockRejectedValue(new Error('nope'));
		const { select, onsaved } = show(track());
		await fireEvent.change(select, { target: { value: 'short' } });
		expect(await screen.findByRole('alert')).toBeInTheDocument();
		expect(select.value).toBe('auto');
		expect(onsaved).not.toHaveBeenCalled();
	});
});
