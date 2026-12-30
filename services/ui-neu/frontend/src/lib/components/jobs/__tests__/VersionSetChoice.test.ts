// Open arms the coverage tool reports in VersionSetChoice.svelte are the compiler's `?? ''` fallbacks of
// interpolated text and attributes (`name="{groupName}-pick"`, `name="{groupName}-{name}"`,
// `#{member.row.index}`); every arm of the component's own expressions runs below.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent, waitFor, within } from '$lib/testing/render';
import { patchJob, updateTrack } from '$lib/api/jobs';
import VersionSetChoice from '../VersionSetChoice.svelte';
import type { VersionSet } from '$lib/jobs/version-sets';
import { groupTitles } from '$lib/jobs/title-groups';
import { bladeRunnerTracks } from '../../../__fixtures__/version-sets';
import { createJob } from '../../../__fixtures__/job';
import type { TrackView } from '$lib/types/api.gen';

vi.mock('$lib/api/jobs', () => ({ patchJob: vi.fn(), updateTrack: vi.fn() }));

const THREE = ['00334.mpls:1', '00334.mpls:2', '00342.mpls'];

function setOf(tracks: TrackView[]): VersionSet {
	const found = groupTitles(tracks)
		.flatMap((g) => g.families)
		.find((f) => f.kind === 'versions')?.set;
	if (!found) throw new Error('no set');
	return found;
}

function show(
	tracks: TrackView[],
	over: { canEdit?: boolean; status?: 'awaiting_review' | 'ripping'; onrefresh?: () => void } = {}
) {
	const onrefresh = over.onrefresh ?? vi.fn();
	renderComponent(VersionSetChoice, {
		props: {
			job: createJob({ status: over.status ?? 'awaiting_review', rip_invocation: 'per_title' }),
			set: setOf(tracks),
			tracks,
			canEdit: over.canEdit ?? true,
			onrefresh
		}
	});
	return onrefresh;
}

const three = () => bladeRunnerTracks().filter((t) => THREE.includes(t.source_ref));

beforeEach(() => {
	vi.mocked(patchJob).mockResolvedValue({} as never);
	vi.mocked(updateTrack).mockResolvedValue({} as never);
});
afterEach(() => {
	cleanup();
	vi.clearAllMocks();
});

describe('VersionSetChoice', () => {
	it('lists the angles and the other versions as radios, with the kept one checked', () => {
		show(three());
		expect(screen.getByRole('radio', { name: 'Angle 1' })).toBeChecked();
		expect(screen.getByRole('radio', { name: 'Angle 2' })).not.toBeChecked();
		expect(screen.getByRole('radio', { name: /#5/ })).not.toBeChecked();
		expect(screen.getByText('Same film, 1:49 shorter')).toBeInTheDocument();
		expect(screen.getByText('Same film, other angle')).toBeInTheDocument();
		expect(screen.getByText('00342.mpls')).toBeInTheDocument();
	});

	it('saves a choice as one PATCH that ticks it and unticks the others', async () => {
		const onrefresh = show(three());
		await fireEvent.click(screen.getByRole('radio', { name: 'Angle 2' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(patchJob).toHaveBeenCalledWith('job_1', {
			tracks: [
				{ track_id: 'trk_3', excluded: true },
				{ track_id: 'trk_4', excluded: false },
				{ track_id: 'trk_5', excluded: true }
			]
		});
		await waitFor(() => expect(onrefresh).toHaveBeenCalled());
	});

	it('saves the copy without chapters from the other versions', async () => {
		show(three());
		await fireEvent.click(screen.getByRole('radio', { name: /#5/ }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(vi.mocked(patchJob).mock.calls[0][1].tracks?.map((e) => e.excluded)).toEqual([true, true, false]);
	});

	it('offers the view and the angle as separate choices, and 2D keeps the angle choice', async () => {
		const tracks = bladeRunnerTracks().filter(
			(t) => t.source_ref.startsWith('0033') || t.source_ref.startsWith('0034')
		);
		show(tracks);
		expect(screen.getByRole('radio', { name: '3D' })).toBeChecked();
		expect(screen.getByRole('radio', { name: '2D' })).not.toBeChecked();
		await fireEvent.click(screen.getByRole('radio', { name: '2D' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		// the 2D twin at angle 1 is ticked, nothing else
		const edits = vi.mocked(patchJob).mock.calls[0][1].tracks ?? [];
		expect(edits.filter((e) => e.excluded === false).map((e) => e.track_id)).toEqual(['trk_6']);
	});

	it('keeps the angle when the view changes', async () => {
		const tracks = bladeRunnerTracks().filter((t) => !['00400.mpls', '00102.mpls'].includes(t.source_ref));
		tracks.find((t) => t.source_ref === '00334.mpls:1')!.excluded = true;
		tracks.find((t) => t.source_ref === '00334.mpls:2')!.excluded = false;
		show(tracks);
		await fireEvent.click(screen.getByRole('radio', { name: '2D' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		const edits = vi.mocked(patchJob).mock.calls[0][1].tracks ?? [];
		expect(edits.filter((e) => e.excluded === false).map((e) => e.track_id)).toEqual(['trk_11']);
	});

	it('shows the angle choice of the chosen view', () => {
		show(bladeRunnerTracks());
		expect(screen.getByRole('radio', { name: 'Angle 1' })).toBeChecked();
		expect(screen.getByRole('radio', { name: 'Angle 2' })).not.toBeChecked();
	});

	it('lists a lone view and a lone angle as plain radios', () => {
		const tracks = [
			bladeRunnerTracks()[3],
			{ ...bladeRunnerTracks()[5], title_class_ref: '00334.mpls:1' }
		] as TrackView[];
		show(tracks);
		// the two versions and the Keep both pick; Keep both covers keeping more than one
		expect(screen.getAllByRole('radio')).toHaveLength(3);
		expect(screen.queryByRole('checkbox', { name: 'Keep more than one' })).toBeNull();
	});

	it('keeps more than one through checkboxes, and ticking one saves the whole list', async () => {
		show(three());
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		expect(patchJob).not.toHaveBeenCalled();
		expect(screen.queryAllByRole('radio')).toHaveLength(0);
		const boxes = screen.getAllByRole('checkbox', { name: /^#/ });
		expect(boxes).toHaveLength(3);
		await fireEvent.click(boxes[2]);
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(vi.mocked(patchJob).mock.calls[0][1].tracks?.map((e) => e.excluded)).toEqual([false, true, false]);
	});

	it('opens in checkbox mode when two are kept, and going back to one keeps the first', async () => {
		const tracks = three();
		tracks[2].excluded = false;
		show(tracks);
		const toggle = screen.getByRole('checkbox', { name: 'Keep more than one' });
		expect(toggle).toBeChecked();
		await fireEvent.click(toggle);
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(vi.mocked(patchJob).mock.calls[0][1].tracks?.map((e) => e.excluded)).toEqual([false, true, true]);
	});

	it('disables a title MakeMKV cannot rip, and one that was not ripped', () => {
		const tracks = three();
		tracks[1].unrippable = true;
		tracks[2].status = 'skipped';
		show(tracks, { status: 'ripping' });
		expect(screen.getByRole('radio', { name: 'Angle 2' })).toBeDisabled();
		expect(screen.getByRole('radio', { name: /#5/ })).toBeDisabled();
		expect(screen.getByRole('radio', { name: 'Angle 1' })).not.toBeDisabled();
		expect(screen.getByText("Not in MakeMKV's list")).toBeInTheDocument();
		// Keep all cannot keep a title that will not rip
		expect(screen.getByRole('radio', { name: 'Keep all 3' })).toBeDisabled();
	});

	it('is read-only for a non-admin', () => {
		show(three(), { canEdit: false });
		for (const radio of screen.getAllByRole('radio')) expect(radio).toBeDisabled();
		expect(screen.getByRole('checkbox', { name: 'Keep more than one' })).toBeDisabled();
	});

	it('says what a 3D set needs, in the shared alert', () => {
		show(three());
		const note = screen.getByText('3D titles keep their 3D only with a passthrough session.').closest('.alert');
		expect(note).toHaveClass('alert-info');
		expect(note?.querySelector('svg')).toHaveAttribute('data-icon', 'info');
	});

	it('shows a failed save and stays on the choice', async () => {
		vi.mocked(patchJob).mockRejectedValueOnce(new Error('boom'));
		const onrefresh = show(three());
		await fireEvent.click(screen.getByRole('radio', { name: 'Angle 2' }));
		expect(await screen.findByText(/boom/)).toBeInTheDocument();
		expect(onrefresh).not.toHaveBeenCalled();
	});

	it('names each version with its chips', () => {
		show(three());
		expect(screen.getAllByText('3D').length).toBeGreaterThan(0);
	});

	it('opens with nothing checked when no version is kept, anchored on the main one', () => {
		const tracks = three().map((t) => ({ ...t, excluded: true }));
		show(tracks);
		for (const radio of screen.getAllByRole('radio')) expect(radio).not.toBeChecked();
		expect(screen.getByRole('radio', { name: 'Angle 1' })).toBeEnabled();
	});

	it('unticking a box in checkbox mode saves the list without it', async () => {
		const tracks = three();
		tracks[2].excluded = false;
		show(tracks);
		await fireEvent.click(screen.getByRole('checkbox', { name: /^#5/ }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(vi.mocked(patchJob).mock.calls[0][1].tracks?.map((e) => e.excluded)).toEqual([false, true, true]);
	});

	it('offers only the view when each view has one angle, and no other versions', () => {
		const tracks = bladeRunnerTracks().filter((t) => ['00334.mpls:1', '00343.mpls:1'].includes(t.source_ref));
		show(tracks);
		expect(screen.getByRole('radio', { name: '3D' })).toBeChecked();
		expect(screen.queryByRole('radio', { name: /^Angle/ })).toBeNull();
		expect(screen.queryByText('Other versions')).toBeNull();
	});

	it('says nothing about 3D for a set without a 3D title', () => {
		const tracks = bladeRunnerTracks()
			.filter((t) => ['00343.mpls:1', '00343.mpls:2'].includes(t.source_ref))
			.map((t) => ({ ...t, title_class: t.source_ref.endsWith(':1') ? ('primary' as const) : t.title_class }));
		tracks[1].title_class_ref = '00343.mpls:1';
		show(tracks);
		expect(screen.queryByText('3D titles keep their 3D only with a passthrough session.')).toBeNull();
	});
});

describe('VersionSetChoice edition names', () => {
	const allKept = () => three().map((t) => ({ ...t, excluded: false }));
	const twoKept = () => three().map((t) => ({ ...t, excluded: t.id === 'trk_5' }));

	it('names each kept version in its row when more than one is kept', async () => {
		const onrefresh = show(twoKept());
		const edits = screen.getAllByRole('textbox', { name: 'Edition name' });
		expect(edits).toHaveLength(2);
		expect(edits[1].closest('tr')).toHaveTextContent('00334.mpls:2');
		const input = edits[1];
		await fireEvent.input(input, { target: { value: 'Theatrical' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		await waitFor(() =>
			expect(updateTrack).toHaveBeenCalledWith(expect.any(String), 'trk_4', { edition: 'Theatrical' })
		);
		await waitFor(() => expect(onrefresh).toHaveBeenCalled());
	});

	it('shows a stored name read-only to a reader', () => {
		show(
			twoKept().map((t) => (t.id === 'trk_3' ? { ...t, edition: 'Theatrical 3D' } : t)),
			{ canEdit: false }
		);
		expect(screen.queryByRole('textbox', { name: 'Edition name' })).toBeNull();
		expect(screen.getByText('Theatrical 3D')).toBeInTheDocument();
	});

	it('edition field appears only when both are kept', () => {
		show(three());
		expect(screen.queryByRole('textbox', { name: 'Edition name' })).toBeNull();
		expect(screen.queryByTestId('version-edition')).toBeNull();
		expect(screen.queryByText('Names this version in the rows and in output file names.')).toBeNull();
		cleanup();
		const pair = bladeRunnerTracks()
			.filter((t) => ['trk_3', 'trk_6'].includes(t.id))
			.map((t) => ({ ...t, excluded: false }));
		show(pair);
		expect(screen.getByRole('radio', { name: 'Keep both' })).toBeChecked();
		expect(screen.getAllByTestId('version-edition')).toHaveLength(2);
		expect(screen.getByText('Names this version in the rows and in output file names.')).toBeInTheDocument();
	});

	it('names every version once all are kept', () => {
		show(allKept());
		expect(screen.getAllByRole('textbox', { name: 'Edition name' })).toHaveLength(3);
	});
});

// The Neon Skyline 3D seed: main 3D #3 (angle 1), angle 2 #4, shorter cut #5, 2D view #6, extra intro #7.
const neon = () => bladeRunnerTracks().filter((t) => ['trk_3', 'trk_4', 'trk_5', 'trk_6', 'trk_7'].includes(t.id));
const keptIds = (call = 0) =>
	(vi.mocked(patchJob).mock.calls[call][1].tracks ?? []).filter((e) => e.excluded === false).map((e) => e.track_id);

describe('VersionSetChoice, the panel', () => {
	it('explains the choice', () => {
		show(neon());
		expect(screen.getByText('Which version of the film to keep')).toBeInTheDocument();
		expect(
			screen.getByText('Keep all of them, or pick a view and an angle, or one of the other versions.')
		).toBeInTheDocument();
	});

	it('chooser lists the kept version first and Keep both last', () => {
		const pair = bladeRunnerTracks()
			.filter((t) => ['trk_3', 'trk_6'].includes(t.id))
			.map((t) => ({ ...t, excluded: t.id === 'trk_3', expected_size_bytes: 31 * 1024 ** 3 }));
		show(pair);
		const rows = screen.getAllByRole('row').slice(1);
		expect(rows).toHaveLength(3);
		expect(rows[0]).toHaveTextContent('00343.mpls:1');
		expect(rows[0]).toHaveAttribute('data-selected', 'true');
		expect(within(rows[0]).getByRole('radio')).toBeChecked();
		expect(rows[1]).toHaveTextContent('00334.mpls:1');
		expect(rows[1]).toHaveAttribute('data-selected', 'false');
		expect(rows[2]).toHaveTextContent('Keep both, about 62 GB. Each then gets an edition name for its file.');
		expect(within(rows[2]).getByRole('radio', { name: 'Keep both' })).not.toBeChecked();
		// the Rip column holds the radio
		const headers = screen.getAllByRole('columnheader').map((h) => h.textContent?.trim());
		expect(headers).toEqual(['Title', 'Length', 'Size', 'Rip', 'Source']);
		expect(within(rows[0]).getAllByRole('cell')[headers.indexOf('Rip')]).toContainElement(
			within(rows[0]).getByRole('radio')
		);
	});

	it('offers Keep all with its count, size and what it keeps', () => {
		show(neon());
		const all = screen.getByTestId('version-all');
		expect(all).toHaveTextContent(/Keep all 5, about [\d.]+ GB\. Each then gets an edition name for its file\./);
		expect(all).toHaveTextContent(
			'Keeps all 5 versions of this film: both views, both angles, the shorter cut and the one with a short extra'
		);
	});

	it('ticks every member from Keep all, in one PATCH, without touching the policy', async () => {
		show(neon());
		await fireEvent.click(screen.getByRole('radio', { name: 'Keep all 5' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(Object.keys(vi.mocked(patchJob).mock.calls[0][1])).toEqual(['tracks']);
		expect(keptIds()).toEqual(['trk_3', 'trk_4', 'trk_5', 'trk_6', 'trk_7']);
	});

	it('shows each row with its length, size, role, source ref and class label', () => {
		show(neon());
		const angle = screen.getByRole('radio', { name: /^#4 / }).closest('tr') as HTMLElement;
		expect(angle).toHaveTextContent('Same film, other angle');
		expect(angle).toHaveTextContent('00334.mpls:2');
		expect(angle).toHaveTextContent('Angle 2 of #3');
		expect(angle).toHaveTextContent(/\d+h \d+m \d+s/);
		expect(angle).toHaveTextContent(/[\d.]+ GB/);
	});

	it('shows how an other version differs from the main version', () => {
		show(neon());
		expect(screen.getByText('Same film, 1:49 shorter')).toBeInTheDocument();
		expect(screen.getByText(/Same film plus a short extra, \d+:\d\d longer/)).toBeInTheDocument();
	});

	it('combines the view and the angle: a view without the current angle lands on its own angle', async () => {
		const tracks = neon();
		tracks.find((t) => t.id === 'trk_3')!.excluded = true;
		tracks.find((t) => t.id === 'trk_4')!.excluded = false;
		show(tracks);
		await fireEvent.click(screen.getByRole('radio', { name: '2D' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(keptIds()).toEqual(['trk_6']);
	});

	it('combines the view and the angle: an angle keeps the current view when it has it', async () => {
		const tracks = bladeRunnerTracks().filter((t) => !['00400.mpls', '00102.mpls'].includes(t.source_ref));
		tracks.find((t) => t.source_ref === '00334.mpls:1')!.excluded = true;
		tracks.find((t) => t.source_ref === '00343.mpls:1')!.excluded = false;
		show(tracks);
		await fireEvent.click(screen.getByRole('radio', { name: 'Angle 2' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(keptIds()).toEqual(['trk_11']);
	});

	it('moves to the title that has the angle when the view lacks it', async () => {
		const tracks = neon();
		tracks.find((t) => t.id === 'trk_3')!.excluded = true;
		tracks.find((t) => t.id === 'trk_6')!.excluded = false;
		show(tracks);
		expect(screen.getByRole('radio', { name: 'Angle 1' })).toBeChecked();
		await fireEvent.click(screen.getByRole('radio', { name: 'Angle 2' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(keptIds()).toEqual(['trk_4']);
	});

	it('shows Keep all picked as a radio, with no view or angle checked', () => {
		show(neon().map((t) => ({ ...t, excluded: false })));
		expect(screen.getByRole('radio', { name: 'Keep all 5' })).toBeChecked();
		expect(screen.getByRole('radio', { name: '3D' })).not.toBeChecked();
		expect(screen.getByRole('checkbox', { name: 'Keep more than one' })).not.toBeChecked();
	});

	it('shows the hint and checkboxes under Keep more than one, Keep all included', async () => {
		show(neon());
		expect(screen.queryByText('Tick every version to keep.')).toBeNull();
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		expect(screen.getByText('Tick every version to keep.')).toBeInTheDocument();
		expect(screen.getByRole('checkbox', { name: 'Keep all 5' })).not.toBeChecked();
		expect(screen.queryAllByRole('radio')).toHaveLength(0);
	});

	it('ticks and unticks Keep all in checkbox mode; unticking keeps the main version', async () => {
		show(neon());
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep all 5' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(keptIds()).toEqual(['trk_3', 'trk_4', 'trk_5', 'trk_6', 'trk_7']);
		cleanup();
		vi.clearAllMocks();
		show(neon().map((t) => ({ ...t, excluded: false })));
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep all 5' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(keptIds()).toEqual(['trk_3']);
	});

	it('folds many ticked back to the first of them, never to one that cannot be ticked', async () => {
		const tracks = neon();
		tracks.find((t) => t.id === 'trk_3')!.excluded = true;
		for (const id of ['trk_4', 'trk_6']) tracks.find((t) => t.id === id)!.excluded = false;
		show(tracks);
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(keptIds()).toEqual(['trk_4']);
		cleanup();
		vi.clearAllMocks();
		tracks.find((t) => t.id === 'trk_4')!.unrippable = true;
		show(tracks);
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(keptIds()).toEqual(['trk_6']);
	});

	it('leaves the ticks alone when every ticked member is locked', async () => {
		const tracks = neon();
		tracks.find((t) => t.id === 'trk_3')!.excluded = true;
		for (const id of ['trk_4', 'trk_6']) {
			const track = tracks.find((t) => t.id === id)!;
			track.excluded = false;
			track.unrippable = true;
		}
		show(tracks);
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		expect(patchJob).not.toHaveBeenCalled();
	});

	it('explains why Keep all is disabled', () => {
		const tracks = neon();
		tracks[1].unrippable = true;
		show(tracks);
		const all = screen.getByRole('radio', { name: 'Keep all 5' });
		expect(all).toBeDisabled();
		expect(all).toHaveAttribute('title', 'One of the versions cannot be ticked, so they cannot all be kept.');
		cleanup();
		show(neon());
		expect(screen.getByRole('radio', { name: 'Keep all 5' })).not.toHaveAttribute('title');
	});

	it('folds only an other version back to that version, and leaves Keep all alone', async () => {
		const tracks = neon();
		tracks.find((t) => t.id === 'trk_3')!.excluded = true;
		for (const id of ['trk_5', 'trk_7']) tracks.find((t) => t.id === id)!.excluded = false;
		show(tracks);
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(keptIds()).toEqual(['trk_5']);
		cleanup();
		vi.clearAllMocks();
		show(neon().map((t) => ({ ...t, excluded: false })));
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		expect(patchJob).not.toHaveBeenCalled();
		expect(screen.getByRole('radio', { name: 'Keep all 5' })).toBeChecked();
	});
});
