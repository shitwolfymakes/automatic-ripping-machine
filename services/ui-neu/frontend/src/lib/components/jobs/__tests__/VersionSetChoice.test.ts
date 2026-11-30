import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent, waitFor } from '$lib/testing/render';
import { patchJob, updateTrack } from '$lib/api/jobs';
import VersionSetChoice from '../VersionSetChoice.svelte';
import { groupVersions, isVersionSet, type VersionSet } from '$lib/jobs/version-sets';
import { refIndexOf } from '$lib/jobs/title-class';
import { trackToRow } from '$lib/jobs/review-rows';
import { bladeRunnerTracks } from '../../../__fixtures__/version-sets';
import { createJob } from '../../../__fixtures__/job';
import type { TrackView } from '$lib/types/api.gen';

vi.mock('$lib/api/jobs', () => ({ patchJob: vi.fn(), updateTrack: vi.fn() }));

const THREE = ['00334.mpls:1', '00334.mpls:2', '00342.mpls'];

function setOf(tracks: TrackView[]): VersionSet {
	const refIndex = refIndexOf(tracks);
	const found = groupVersions(tracks.map((t) => trackToRow(t, refIndex))).find(isVersionSet);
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
			job: createJob({ status: over.status ?? 'awaiting_review', rip_method: 'per_title' }),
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
		expect(screen.getByRole('radio', { name: /Angle 1/ })).toBeChecked();
		expect(screen.getByRole('radio', { name: /Angle 2/ })).not.toBeChecked();
		expect(screen.getByRole('radio', { name: /#5/ })).not.toBeChecked();
		expect(screen.getByText('Same film, 1:49 shorter')).toBeInTheDocument();
		expect(screen.getByText('Same film, other angle')).toBeInTheDocument();
		expect(screen.getByText('00342.mpls')).toBeInTheDocument();
	});

	it('saves a choice as one PATCH that ticks it and unticks the others', async () => {
		const onrefresh = show(three());
		await fireEvent.click(screen.getByRole('radio', { name: /Angle 2/ }));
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
		expect(screen.getByRole('radio', { name: /Angle 1/ })).toBeChecked();
		expect(screen.getByRole('radio', { name: /Angle 2/ })).not.toBeChecked();
	});

	it('lists a lone view and a lone angle as plain radios', () => {
		const tracks = [
			bladeRunnerTracks()[3],
			{ ...bladeRunnerTracks()[5], title_class_ref: '00334.mpls:1' }
		] as TrackView[];
		show(tracks);
		// the two versions and the All versions pick
		expect(screen.getAllByRole('radio')).toHaveLength(3);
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
		expect(screen.getByRole('radio', { name: /Angle 2/ })).toBeDisabled();
		expect(screen.getByRole('radio', { name: /#5/ })).toBeDisabled();
		expect(screen.getByRole('radio', { name: /Angle 1/ })).not.toBeDisabled();
		expect(screen.getByText("MakeMKV can't rip this")).toBeInTheDocument();
	});

	it('is read-only for a non-admin', () => {
		show(three(), { canEdit: false });
		for (const radio of screen.getAllByRole('radio')) expect(radio).toBeDisabled();
		expect(screen.getByRole('checkbox', { name: 'Keep more than one' })).toBeDisabled();
	});

	it('says what a 3D set needs, in the shared alert', () => {
		show(three());
		expect(
			screen.getByText('3D titles keep their 3D only with a passthrough session.').closest('.alert')
		).not.toBeNull();
	});

	it('shows a failed save and stays on the choice', async () => {
		vi.mocked(patchJob).mockRejectedValueOnce(new Error('boom'));
		const onrefresh = show(three());
		await fireEvent.click(screen.getByRole('radio', { name: /Angle 2/ }));
		expect(await screen.findByText(/boom/)).toBeInTheDocument();
		expect(onrefresh).not.toHaveBeenCalled();
	});

	it('names each version with its chips', () => {
		show(three());
		expect(screen.getAllByText('3D').length).toBeGreaterThan(0);
	});
});

// The Neon Skyline 3D seed: main 3D #1 (angle 1), angle 2 #2, shorter cut #3, 2D view #4, extra intro #5.
const neon = () => bladeRunnerTracks().filter((t) => ['trk_3', 'trk_4', 'trk_5', 'trk_6', 'trk_7'].includes(t.id));
const keptIds = (call = 0) =>
	(vi.mocked(patchJob).mock.calls[call][1].tracks ?? []).filter((e) => e.excluded === false).map((e) => e.track_id);

describe('VersionSetChoice, the panel', () => {
	it('explains the choice and shows the edition help without limiting it to several versions', () => {
		show(neon());
		expect(screen.getByText('Which version of the film to keep')).toBeInTheDocument();
		expect(
			screen.getByText('Keep all of them, or pick a view and an angle, or one of the other versions.')
		).toBeInTheDocument();
		expect(screen.getByText('Names this version in the rows and in output file names.')).toBeInTheDocument();
	});

	it('offers All versions with its count, size, sentence and members', () => {
		show(neon());
		const all = screen.getByTestId('version-all');
		expect(all).toHaveTextContent('5 titles');
		expect(all).toHaveTextContent(/in total/);
		expect(all).toHaveTextContent(
			'Keeps every version of this film: both views, both angles, the shorter cut and the one with the extra intro'
		);
		expect(all).toHaveTextContent('#3, #4, #5, #6, #7');
	});

	it('ticks every member from All versions, in one PATCH, without touching the policy', async () => {
		show(neon());
		await fireEvent.click(screen.getByRole('radio', { name: 'All versions' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(Object.keys(vi.mocked(patchJob).mock.calls[0][1])).toEqual(['tracks']);
		expect(keptIds()).toEqual(['trk_3', 'trk_4', 'trk_5', 'trk_6', 'trk_7']);
	});

	it('shows each row with its length, size, role, source ref and class label', () => {
		show(neon());
		const rows = screen.getAllByRole('radio', { name: /Angle 2/ });
		const angle = rows[0].closest('label') as HTMLElement;
		expect(angle).toHaveTextContent('Same film, other angle');
		expect(angle).toHaveTextContent('00334.mpls:2');
		expect(angle).toHaveTextContent('Angle 2 of #3');
		expect(angle).toHaveTextContent(/\d+h \d+m \d+s \|/);
	});

	it('shows how an other version differs from the main version', () => {
		show(neon());
		expect(screen.getByText('Same film, 1:49 shorter')).toBeInTheDocument();
		expect(screen.getByText(/Same film with an extra intro, \d+:\d\d longer/)).toBeInTheDocument();
	});

	it('combines the view and the angle: a view keeps the current angle', async () => {
		const tracks = neon();
		tracks.find((t) => t.id === 'trk_3')!.excluded = true;
		tracks.find((t) => t.id === 'trk_4')!.excluded = false;
		show(tracks);
		await fireEvent.click(screen.getByRole('radio', { name: '2D' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		// the 2D view has the one angle, so the view wins and lands on its angle 1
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

	it('moves to the nearest title when the view has no such angle', async () => {
		const tracks = neon();
		tracks.find((t) => t.id === 'trk_3')!.excluded = true;
		tracks.find((t) => t.id === 'trk_6')!.excluded = false;
		show(tracks);
		await fireEvent.click(screen.getByRole('radio', { name: 'Angle 2' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		// 2D has no angle 2: the angle just chosen wins, in the other view
		expect(keptIds()).toEqual(['trk_4']);
	});

	it('shows All versions picked as a radio, with no view or angle checked', () => {
		show(neon().map((t) => ({ ...t, excluded: false })));
		expect(screen.getByRole('radio', { name: 'All versions' })).toBeChecked();
		expect(screen.getByRole('radio', { name: '3D' })).not.toBeChecked();
		expect(screen.getByRole('checkbox', { name: 'Keep more than one' })).not.toBeChecked();
	});

	it('shows the hint and checkboxes under Keep more than one, All versions included', async () => {
		show(neon());
		expect(screen.queryByText('Tick every version to keep.')).toBeNull();
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		expect(screen.getByText('Tick every version to keep.')).toBeInTheDocument();
		expect(screen.getByRole('checkbox', { name: 'All versions' })).not.toBeChecked();
		expect(screen.queryAllByRole('radio')).toHaveLength(0);
	});

	it('folds many ticked back to the one view and angle they stand for', async () => {
		const tracks = neon();
		// angle 2 of 3D and the 2D view ticked: the main view wins, with the lowest angle ticked (1),
		// as the mock folds a mixed pick to 3D at angle 1
		tracks.find((t) => t.id === 'trk_3')!.excluded = true;
		for (const id of ['trk_4', 'trk_6']) tracks.find((t) => t.id === id)!.excluded = false;
		show(tracks);
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(keptIds()).toEqual(['trk_3']);
	});

	it('folds only an other version back to that version, and leaves All versions alone', async () => {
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
		expect(screen.getByRole('radio', { name: 'All versions' })).toBeChecked();
	});
});

describe('VersionSetChoice edition names', () => {
	it('names a kept version in place when more than one is kept', async () => {
		const tracks = three().map((t) => ({ ...t, excluded: false }));
		const onrefresh = show(tracks);
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		const edits = screen.getAllByRole('button', { name: 'Edit edition name' });
		expect(edits).toHaveLength(3);
		await fireEvent.click(edits[0]);
		const input = screen.getByRole('textbox', { name: 'edition name' });
		await fireEvent.input(input, { target: { value: 'Theatrical' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		await waitFor(() => expect(onrefresh).toHaveBeenCalled());
	});
});
