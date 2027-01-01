// Open arms the coverage tool reports that are Svelte's, not the component's: the select's
// `value={manual ?? 'auto'}` compiles to `(select.__value = ...) ?? ''`, and each option's
// `value={role}` to `(option.__value = role) ?? ''`; both values are always strings. The
// `aria-label="Category for track {track.index}"` text compiles to `${track.index ?? ''}`, and
// the index is always a number. The keyed `{#each choices}` compiles to a reconciliation branch
// for an option whose key moved, which never happens: the list only ever grows by one at the front.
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

	it('does not say what Auto would give under a manual pick, whose category is the pick', () => {
		const { select } = show(track({ role: 'trailer', category: 'trailer', identity_provenance: { role: 'manual' } }));
		expect(select.options[0].text).toBe('Auto');
	});

	it('shows Auto again after a pick the backend did not keep, once the track reloads', async () => {
		const stored = track({ role: 'trailer', category: 'trailer', identity_provenance: { role: 'thediscdb' } });
		const { rerender } = renderComponent(TrackCategorySelect, {
			props: { jobId: 'job_1', track: stored, isTv: false }
		});
		const select = screen.getByRole('combobox', { name: 'Category for track 1' }) as HTMLSelectElement;
		await fireEvent.change(select, { target: { value: 'trailer' } });
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { role: 'trailer' }));
		expect(select.value).toBe('trailer');
		await rerender({ jobId: 'job_1', track: { ...stored }, isTv: false });
		await waitFor(() => expect(select.value).toBe('auto'));
	});

	it('keeps a pick on screen when the track reloads while its save is on the way', async () => {
		let saved!: (value: never) => void;
		vi.mocked(updateTrack).mockReturnValue(new Promise((resolve) => (saved = resolve)));
		const { rerender } = renderComponent(TrackCategorySelect, {
			props: { jobId: 'job_1', track: track(), isTv: false }
		});
		const select = screen.getByRole('combobox', { name: 'Category for track 1' }) as HTMLSelectElement;
		await fireEvent.change(select, { target: { value: 'short' } });
		await rerender({ jobId: 'job_1', track: track(), isTv: false });
		expect(select.value).toBe('short');
		saved({} as never);
		const kept = track({ role: 'short', category: 'short', identity_provenance: { role: 'manual' } });
		await rerender({ jobId: 'job_1', track: kept, isTv: false });
		await waitFor(() => expect(select.options[0].text).toBe('Auto'));
		expect(select.value).toBe('short');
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

	it('keeps a manual role the menu does not offer, as the first pick', () => {
		const { select } = show(track({ role: 'main', category: 'main', identity_provenance: { role: 'manual' } }), true);
		expect([...select.options].map((o) => o.value).slice(0, 3)).toEqual(['auto', 'main', 'episode']);
		expect(select.value).toBe('main');
	});

	it('says plain Auto when the API gave no category', () => {
		const { select } = show(track({ category: null }));
		expect(select.options[0].text).toBe('Auto');
	});

	it('puts a manual pick back when its change fails', async () => {
		vi.mocked(updateTrack).mockRejectedValue(new Error('nope'));
		const { select } = show(track({ role: 'trailer', category: 'trailer', identity_provenance: { role: 'manual' } }));
		await fireEvent.change(select, { target: { value: 'short' } });
		expect(await screen.findByRole('alert')).toBeInTheDocument();
		expect(select.value).toBe('trailer');
	});

	it('saves without an owner to tell', async () => {
		renderComponent(TrackCategorySelect, { props: { jobId: 'job_1', track: track(), isTv: false } });
		const select = screen.getByRole('combobox', { name: 'Category for track 1' });
		await fireEvent.change(select, { target: { value: 'short' } });
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { role: 'short' }));
		expect(screen.queryByRole('alert')).toBeNull();
	});
});
