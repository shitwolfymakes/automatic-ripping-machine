// Open arms the coverage tool reports in VersionSetChoice.svelte are the compiler's `?? ''` fallbacks of
// interpolated text and attributes (`name="{groupName}-view"`, `name="{groupName}-pick"`, `Angle {angle}`,
// `#{member.row.index}`, `{set.members.length} titles`, the length | size line); every arm of the component's own
// expressions runs below.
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
		// All versions cannot keep a title that will not rip
		expect(screen.getByRole('radio', { name: 'All versions' })).toBeDisabled();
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

	it('shows a failed save and puts the stored choice back on the radios', async () => {
		vi.mocked(patchJob).mockRejectedValueOnce(new Error('boom'));
		const onrefresh = show(three());
		await fireEvent.click(screen.getByRole('radio', { name: /Angle 2/ }));
		expect(await screen.findByText(/boom/)).toBeInTheDocument();
		expect(onrefresh).not.toHaveBeenCalled();
		expect(screen.getByRole('radio', { name: /Angle 1/ })).toBeChecked();
		expect(screen.getByRole('radio', { name: /Angle 2/ })).not.toBeChecked();
	});

	it('puts the stored tick back after a failed save in checkbox mode', async () => {
		show(three());
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		vi.mocked(patchJob).mockRejectedValueOnce(new Error('boom'));
		await fireEvent.click(screen.getByRole('checkbox', { name: /^#4/ }));
		expect(await screen.findByText(/boom/)).toBeInTheDocument();
		expect(screen.getByRole('checkbox', { name: /^#4/ })).not.toBeChecked();
		expect(screen.getByRole('checkbox', { name: 'Keep more than one' })).toBeChecked();
	});

	it('leaves "Keep more than one" on when going back to one fails', async () => {
		show(three().map((t) => ({ ...t, excluded: t.id === 'trk_5' })));
		vi.mocked(patchJob).mockRejectedValueOnce(new Error('boom'));
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		expect(await screen.findByText(/boom/)).toBeInTheDocument();
		expect(screen.getByRole('checkbox', { name: 'Keep more than one' })).toBeChecked();
		expect(screen.getByRole('checkbox', { name: /^#4/ })).toBeChecked();
	});

	const tickedIn = (call: number) =>
		vi
			.mocked(patchJob)
			.mock.calls[call][1].tracks!.filter((e) => e.excluded === false)
			.map((e) => e.track_id);

	it('builds a second tick on the first one before the reload has brought it', async () => {
		show(three());
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		await fireEvent.click(screen.getByRole('checkbox', { name: /^#4/ }));
		await waitFor(() => expect(screen.getByRole('checkbox', { name: /^#5/ })).toBeEnabled());
		await fireEvent.click(screen.getByRole('checkbox', { name: /^#5/ }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(2));
		expect(tickedIn(0)).toEqual(['trk_3', 'trk_4']);
		expect(tickedIn(1)).toEqual(['trk_3', 'trk_4', 'trk_5']);
	});

	it('folds "Keep more than one" from the ticks as last saved, before the reload has brought them', async () => {
		show(three());
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		await fireEvent.click(screen.getByRole('checkbox', { name: /^#4/ }));
		await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Keep more than one' })).toBeEnabled());
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(2));
		expect(tickedIn(1)).toEqual(['trk_3']);
	});

	it('leaves the ticks alone when every version was just saved and "Keep more than one" goes off', async () => {
		show(three());
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		await fireEvent.click(screen.getByRole('checkbox', { name: 'All versions' }));
		await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Keep more than one' })).toBeEnabled());
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		expect(patchJob).toHaveBeenCalledTimes(1);
		expect(tickedIn(0)).toEqual(['trk_3', 'trk_4', 'trk_5']);
	});

	it('shows the stored choice again when keeping all versions is refused', async () => {
		show(three());
		vi.mocked(patchJob).mockRejectedValueOnce(new Error('boom'));
		await fireEvent.click(screen.getByRole('radio', { name: 'All versions' }));
		expect(await screen.findByText(/boom/)).toBeInTheDocument();
		expect(screen.getByRole('radio', { name: 'All versions' })).not.toBeChecked();
		expect(screen.getByRole('radio', { name: /Angle 1/ })).toBeChecked();
	});

	const keeping = (ids: string[], kept: string[]) =>
		bladeRunnerTracks()
			.filter((t) => ids.includes(t.id))
			.map((t) => ({ ...t, excluded: !kept.includes(t.id) }));

	it('reads All versions, not the main version, as the pick of a set kept whole that has no view or angle', async () => {
		show(keeping(['trk_3', 'trk_5'], ['trk_3', 'trk_5']));
		expect(screen.getByRole('radio', { name: 'All versions' })).toBeChecked();
		expect(screen.getByRole('radio', { name: /^#3/ })).not.toBeChecked();
		await fireEvent.click(screen.getByRole('radio', { name: /^#3/ }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(tickedIn(0)).toEqual(['trk_3']);
	});

	it('keeps "Keep more than one" on when every ticked version is locked and it cannot fold', async () => {
		const ids = ['trk_3', 'trk_4', 'trk_5', 'trk_6', 'trk_7'];
		show(keeping(ids, ['trk_4', 'trk_6']).map((t) => ({ ...t, unrippable: !t.excluded })));
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		expect(patchJob).not.toHaveBeenCalled();
		expect(screen.queryAllByRole('radio')).toHaveLength(0);
		expect(screen.getByRole('checkbox', { name: 'Keep more than one' })).toBeChecked();
	});

	it('does not carry a name being typed for one version over to the next one picked', async () => {
		const ids = ['trk_3', 'trk_4', 'trk_5', 'trk_6', 'trk_7'];
		const tracks = keeping(ids, ['trk_3']);
		vi.mocked(updateTrack).mockRejectedValueOnce(new Error('boom'));
		const { rerender } = renderComponent(VersionSetChoice, {
			props: { job: createJob({ status: 'awaiting_review' }), set: setOf(tracks), tracks, canEdit: true }
		});
		await fireEvent.click(screen.getByRole('button', { name: 'Edit Edition name' }));
		const input = screen.getByRole('textbox', { name: 'Edition name' });
		await fireEvent.input(input, { target: { value: 'Name for 3' } });
		await fireEvent.blur(input);
		await screen.findByText(/boom/);
		await fireEvent.click(screen.getByRole('radio', { name: 'Angle 2' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		const reloaded = keeping(ids, ['trk_4']);
		await rerender({ set: setOf(reloaded), tracks: reloaded });
		expect(screen.queryByRole('textbox', { name: 'Edition name' })).toBeNull();
		expect(screen.getByRole('button', { name: 'Edit Edition name' })).toBeInTheDocument();
	});

	it('builds the next tick on the reloaded set once it arrives', async () => {
		const tracks = three();
		const { rerender } = renderComponent(VersionSetChoice, {
			props: { job: createJob({ status: 'awaiting_review' }), set: setOf(tracks), tracks, canEdit: true }
		});
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		await fireEvent.click(screen.getByRole('checkbox', { name: /^#4/ }));
		await waitFor(() => expect(screen.getByRole('checkbox', { name: /^#5/ })).toBeEnabled());
		// The reload shows the operator unticked #3 elsewhere and the save kept #4.
		const reloaded = tracks.map((t) => ({ ...t, excluded: t.id !== 'trk_4' }));
		await rerender({ set: setOf(reloaded), tracks: reloaded });
		await fireEvent.click(screen.getByRole('checkbox', { name: /^#5/ }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(2));
		expect(tickedIn(1)).toEqual(['trk_4', 'trk_5']);
	});

	it('names each version with its chips', () => {
		show(three());
		expect(screen.getAllByText('3D').length).toBeGreaterThan(0);
	});

	it('opens with nothing checked when no version is kept, anchored on the main one', () => {
		const tracks = three().map((t) => ({ ...t, excluded: true }));
		show(tracks);
		for (const radio of screen.getAllByRole('radio')) expect(radio).not.toBeChecked();
		expect(screen.getByRole('radio', { name: /Angle 1/ })).toBeEnabled();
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
		expect(screen.queryByRole('radio', { name: /Angle/ })).toBeNull();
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

	it('names each version in place when more than one is kept', async () => {
		const onrefresh = show(twoKept());
		const edits = screen.getAllByRole('button', { name: 'Edit Edition name' });
		expect(edits).toHaveLength(3);
		await fireEvent.click(edits[1]);
		const input = screen.getByRole('textbox', { name: 'Edition name' });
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
		expect(screen.queryByRole('button', { name: 'Edit Edition name' })).toBeNull();
		expect(screen.getByText('Theatrical 3D')).toBeInTheDocument();
	});

	it('names the one kept version too, under the choice', async () => {
		show(three());
		const edits = screen.getAllByRole('button', { name: 'Edit Edition name' });
		expect(edits).toHaveLength(1);
		expect(screen.getByTestId('version-edition')).toBeInTheDocument();
		await fireEvent.click(edits[0]);
		const input = screen.getByRole('textbox', { name: 'Edition name' });
		await fireEvent.input(input, { target: { value: '3D' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith(expect.any(String), 'trk_3', { edition: '3D' }));
	});

	it('offers no name while All versions is picked, until Keep more than one names each', async () => {
		show(allKept());
		expect(screen.queryByRole('button', { name: 'Edit Edition name' })).toBeNull();
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		expect(screen.getAllByRole('button', { name: 'Edit Edition name' })).toHaveLength(3);
	});
});

// The Neon Skyline 3D seed: main 3D #3 (angle 1), angle 2 #4, shorter cut #5, 2D view #6, extra intro #7.
const neon = () => bladeRunnerTracks().filter((t) => ['trk_3', 'trk_4', 'trk_5', 'trk_6', 'trk_7'].includes(t.id));
const keptIds = (call = 0) =>
	(vi.mocked(patchJob).mock.calls[call][1].tracks ?? []).filter((e) => e.excluded === false).map((e) => e.track_id);

describe('VersionSetChoice, the panel', () => {
	it('explains the choice and shows the edition help whether one version is kept or several', async () => {
		show(neon());
		expect(screen.getByText('Which version of the film to keep')).toBeInTheDocument();
		expect(
			screen.getByText('Keep all of them, or pick a view and an angle, or one of the other versions.')
		).toBeInTheDocument();
		expect(screen.getByText('Names this version in the rows and in output file names.')).toBeInTheDocument();
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		expect(screen.getByText('Names this version in the rows and in output file names.')).toBeInTheDocument();
	});

	it('offers All versions with its count, size, sentence and members', () => {
		show(neon());
		const all = screen.getByTestId('version-all');
		expect(all).toHaveTextContent('5 titles');
		expect(all).toHaveTextContent(/~[\d.]+ GB in total/);
		expect(all).toHaveTextContent(
			'Keeps all 5 versions of this film: both views, both angles, the shorter cut and the one with a short extra'
		);
		expect(all).toHaveTextContent('#3, #4, #5, #6, #7');
	});

	it('says the size is unknown when no member has one', () => {
		show(neon().map((t) => ({ ...t, size_bytes: null, expected_size_bytes: null })));
		expect(screen.getByTestId('version-all')).toHaveTextContent('size unknown');
		expect(screen.getByTestId('version-all')).not.toHaveTextContent('in total');
	});

	it('explains why All versions is disabled', () => {
		const tracks = neon();
		tracks[1].unrippable = true;
		show(tracks);
		const all = screen.getByRole('radio', { name: 'All versions' });
		expect(all).toBeDisabled();
		expect(all).toHaveAttribute('title', 'One of the versions cannot be ticked, so they cannot all be kept.');
		cleanup();
		show(neon());
		expect(screen.getByRole('radio', { name: 'All versions' })).not.toHaveAttribute('title');
	});

	it('marks an angle that only the other view has with that view', () => {
		// 3D angle 1 kept, a 2D twin at angle 1 and a 2D angle 2: Angle 2 moves to 2D, and says so.
		show(bladeRunnerTracks().filter((t) => ['trk_3', 'trk_6', 'trk_11'].includes(t.id)));
		const angle2 = screen.getByRole('radio', { name: 'Angle 2' }).closest('label') as HTMLElement;
		expect(angle2).toHaveTextContent('2D');
		const angle1 = screen.getByRole('radio', { name: 'Angle 1' }).closest('label') as HTMLElement;
		expect(angle1.querySelector('.chip-info')).toBeNull();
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
		const angle = screen.getByRole('radio', { name: 'Angle 2' }).closest('label') as HTMLElement;
		expect(angle).toHaveTextContent('Same film, other angle');
		expect(angle).toHaveTextContent('00334.mpls:2');
		expect(angle).toHaveTextContent('Angle 2 of #3');
		expect(angle).toHaveTextContent(/\d+h \d+m \d+s \|/);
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

	it('ticks and unticks All versions in checkbox mode; unticking keeps the main version', async () => {
		show(neon());
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		await fireEvent.click(screen.getByRole('checkbox', { name: 'All versions' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(keptIds()).toEqual(['trk_3', 'trk_4', 'trk_5', 'trk_6', 'trk_7']);
		cleanup();
		vi.clearAllMocks();
		show(neon().map((t) => ({ ...t, excluded: false })));
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Keep more than one' }));
		await fireEvent.click(screen.getByRole('checkbox', { name: 'All versions' }));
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
