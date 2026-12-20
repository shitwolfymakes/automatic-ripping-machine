import { describe, it, expect } from 'vitest';
import {
	angleChoices,
	choiceEdits,
	groupVersions,
	hasVersionSets,
	isVersionSet,
	otherMembers,
	parseTitleRef,
	tickedMembers,
	versionChips,
	versionLine,
	versionSummary,
	viewChoices,
	type VersionSet
} from '../version-sets';
import { groupDecoys, refIndexOf } from '../title-class';
import { trackToRow, type ReviewRow } from '../review-rows';
import { bladeRunnerTracks } from '../../__fixtures__/version-sets';
import { createTrack } from '../../__fixtures__/job';
import type { TrackView } from '$lib/types/api.gen';

function rowsOf(tracks: TrackView[]): ReviewRow[] {
	const refIndex = refIndexOf(tracks);
	return tracks.map((t) => trackToRow(t, refIndex));
}

function setOf(tracks: TrackView[]): VersionSet {
	const found = groupVersions(rowsOf(tracks)).find(isVersionSet);
	if (!found) throw new Error('no set');
	return found;
}

/** Two angles of a 3D feature and a shorter copy, as on the real disc. */
function threeVersions(): TrackView[] {
	return bladeRunnerTracks().filter((t) => ['00334.mpls:1', '00334.mpls:2', '00342.mpls'].includes(t.source_ref));
}

describe('parseTitleRef', () => {
	it('reads a plain ref and an angle ref', () => {
		expect(parseTitleRef('00334.mpls')).toEqual({ source: '00334.mpls', angle: null });
		expect(parseTitleRef('00334.mpls:2')).toEqual({ source: '00334.mpls', angle: 2 });
	});
	it.each(['', ':2', '00334.mpls:', '00334.mpls:x', '00334.mpls:0'])('%j is malformed', (ref) => {
		expect(parseTitleRef(ref)).toBeNull();
	});
});

describe('groupVersions', () => {
	it('folds the alternates of a pick into one set at the pick position', () => {
		const items = groupVersions(rowsOf(bladeRunnerTracks()));
		const sets = items.filter(isVersionSet);
		expect(sets).toHaveLength(1);
		expect(sets[0].pickRef).toBe('00334.mpls:1');
		expect(sets[0].members.map((m) => [m.row.index, m.kind])).toEqual([
			[3, 'pick'],
			[4, 'angle'],
			[5, 'subset'],
			[6, 'view'],
			[7, 'variant'],
			[11, 'angle']
		]);
	});
	it('keeps every other row, in order, and none of the folded members', () => {
		const items = groupVersions(rowsOf(bladeRunnerTracks()));
		const flat = items.map((i) => (isVersionSet(i) ? `set:${i.pickRef}` : 'decoyGroup' in i ? 'decoys' : i.sourceRef));
		expect(flat).toEqual([
			'00095.mpls',
			'00096.mpls',
			'00102.mpls',
			'set:00334.mpls:1',
			'00400.mpls',
			'00103.mpls',
			'00500.mpls'
		]);
	});
	it('passes a decoy group through where it stands', () => {
		const rows = rowsOf(bladeRunnerTracks());
		const withGroup = groupDecoys(rows, 1);
		const items = groupVersions(withGroup);
		expect(items.some((i) => 'decoyGroup' in i)).toBe(true);
		expect(items.filter(isVersionSet)).toHaveLength(1);
	});
	it('leaves an alternate whose pick is not among the rows as an ordinary row', () => {
		const orphan = createTrack({
			id: 'x',
			index: 0,
			source_ref: 'a.mpls',
			title_class: 'angle',
			title_class_ref: 'gone'
		});
		const items = groupVersions(rowsOf([orphan]));
		expect(items.filter(isVersionSet)).toHaveLength(0);
		expect(items).toHaveLength(1);
	});
	it('makes no set of rows with no alternates', () => {
		const rows = rowsOf([createTrack({ id: 'a', index: 0, source_ref: '0', title_class: 'primary' })]);
		expect(groupVersions(rows).filter(isVersionSet)).toHaveLength(0);
	});
});

describe('axes', () => {
	const set = setOf(bladeRunnerTracks());
	const by = (index: number) => set.members.find((m) => m.row.index === index)!;
	const targets = <T>(choices: { value: T; target: { row: ReviewRow } }[]) =>
		choices.map((c) => [c.value, c.target.row.index]);
	it('lists the views present, each with the member it lands on', () => {
		expect(targets(viewChoices(set, by(3)))).toEqual([
			['3d', 3],
			['2d', 6]
		]);
	});
	it('lists the angles of the anchor view, ascending, each with its member', () => {
		expect(targets(angleChoices(set, by(3)))).toEqual([
			[1, 3],
			[2, 4]
		]);
		expect(targets(angleChoices(set, by(11)))).toEqual([
			[1, 6],
			[2, 11]
		]);
	});
	it('leaves the subset and the variant off the grid', () => {
		expect(otherMembers(set).map((m) => m.row.index)).toEqual([5, 7]);
	});
	it('picking 2D keeps the angle when the 2D view has it (D60: independent axes)', () => {
		expect(targets(viewChoices(set, by(4)))).toEqual([
			['3d', 4],
			['2d', 11]
		]);
	});
	it('picking a view without the current angle falls to its first angle', () => {
		const twin = setOf([
			...threeVersions(),
			createTrack({
				id: 'v',
				index: 9,
				source_ref: '00343.mpls',
				title_class: 'view',
				title_class_ref: '00334.mpls:1',
				excluded: true
			})
		]);
		const onAngle2 = twin.members.find((m) => m.row.index === 4)!;
		expect(targets(viewChoices(twin, onAngle2))).toEqual([
			['3d', 4],
			['2d', 9]
		]);
	});
	it('a subset stands at its own view, angle 1', () => {
		expect(targets(viewChoices(set, by(5)))).toEqual([
			['3d', 3],
			['2d', 6]
		]);
		expect(targets(angleChoices(set, by(5)))).toEqual([
			[1, 3],
			[2, 4]
		]);
	});
});

describe('labels', () => {
	const set = setOf(bladeRunnerTracks());
	const by = (index: number) => set.members.find((m) => m.row.index === index)!;
	it('chips: angle number and the view', () => {
		expect(versionChips(set, by(3))).toEqual(['Angle 1', '3D']);
		expect(versionChips(set, by(4))).toEqual(['Angle 2', '3D']);
		expect(versionChips(set, by(5))).toEqual(['3D']);
		expect(versionChips(set, by(6))).toEqual(['Angle 1', '2D']);
	});
	it('a set of one view and no angles has no chips', () => {
		const plain = setOf([
			createTrack({ id: 'a', index: 0, source_ref: 'a.mpls', title_class: 'primary' }),
			createTrack({
				id: 'b',
				index: 1,
				source_ref: 'b.mpls',
				title_class: 'subset',
				title_class_ref: 'a.mpls',
				expected_duration_seconds: 100
			})
		]);
		expect(plain.members.map((m) => versionChips(plain, m))).toEqual([[], []]);
	});
	it('a line says how the member differs from the pick', () => {
		expect(versionLine(set, by(3))).toBe('Main version');
		expect(versionLine(set, by(4))).toBe('Same film, other angle');
		expect(versionLine(set, by(5))).toBe('Same film, 1:49 shorter');
		expect(versionLine(set, by(6))).toBe('Same film in 2D');
		expect(versionLine(set, by(7))).toBe('Same film with an extra intro, 0:45 longer');
	});
	it('drops the difference when a length is unknown or not different', () => {
		const same = setOf([
			createTrack({ id: 'a', index: 0, source_ref: 'a.mpls', title_class: 'primary', expected_duration_seconds: 100 }),
			createTrack({
				id: 'b',
				index: 1,
				source_ref: 'b.mpls',
				title_class: 'subset',
				title_class_ref: 'a.mpls',
				expected_duration_seconds: 100
			}),
			createTrack({ id: 'c', index: 2, source_ref: 'c.mpls', title_class: 'variant', title_class_ref: 'a.mpls' })
		]);
		expect(versionLine(same, same.members[1])).toBe('Same film');
		expect(versionLine(same, same.members[2])).toBe('Same film with an extra intro');
	});
	it('a view line names the other dimension', () => {
		expect(versionLine(set, by(6))).toContain('2D');
		const threeD = setOf([
			createTrack({ id: 'a', index: 0, source_ref: 'a.mpls', title_class: 'primary' }),
			createTrack({
				id: 'b',
				index: 1,
				source_ref: 'b.mpls',
				title_class: 'view',
				title_class_ref: 'a.mpls',
				stereo_3d: true
			})
		]);
		expect(versionLine(threeD, threeD.members[1])).toBe('Same film in 3D');
	});
});

describe('versionSummary and ticks', () => {
	it('names the one kept version with its length and size', () => {
		const set = setOf(threeVersions());
		expect(versionSummary(set)).toBe('3 versions of the film: keeping #3 (Angle 1, 3D) 2h 43m 27s, ~37.3 GB');
	});
	it('names how many are kept when more than one is', () => {
		const tracks = threeVersions();
		tracks[1].excluded = false;
		expect(versionSummary(setOf(tracks))).toBe('3 versions of the film: keeping #3, #4');
	});
	it('says none is kept', () => {
		const tracks = threeVersions();
		tracks[0].excluded = true;
		expect(versionSummary(setOf(tracks))).toBe('3 versions of the film: none kept');
	});
	it('lists the ticked members', () => {
		expect(tickedMembers(setOf(threeVersions())).map((m) => m.row.index)).toEqual([3]);
	});
});

describe('choiceEdits', () => {
	it('ticks the chosen members and unticks the rest, in one list', () => {
		const set = setOf(threeVersions());
		expect(choiceEdits(set, ['trk_4'])).toEqual([
			{ track_id: 'trk_3', excluded: true },
			{ track_id: 'trk_4', excluded: false },
			{ track_id: 'trk_5', excluded: true }
		]);
	});
	it('ticks several', () => {
		const set = setOf(threeVersions());
		expect(choiceEdits(set, ['trk_3', 'trk_5']).map((e) => e.excluded)).toEqual([false, true, false]);
	});
});

describe('hasVersionSets', () => {
	it('is true when an alternate points at a title that is listed', () => {
		expect(hasVersionSets(bladeRunnerTracks())).toBe(true);
	});
	it('is false for a disc of single titles, and for an alternate of a missing title', () => {
		expect(hasVersionSets([createTrack({ id: 'a', index: 0, source_ref: '0', title_class: 'primary' })])).toBe(false);
		expect(
			hasVersionSets([
				createTrack({ id: 'a', index: 0, source_ref: '0', title_class: 'angle', title_class_ref: 'gone' })
			])
		).toBe(false);
		expect(hasVersionSets([])).toBe(false);
	});
	it('does not count a copy or a decoy as a version', () => {
		const tracks = [
			createTrack({ id: 'a', index: 0, source_ref: '0', title_class: 'primary' }),
			createTrack({ id: 'b', index: 1, source_ref: '1', title_class: 'duplicate', title_class_ref: '0' })
		];
		expect(hasVersionSets(tracks)).toBe(false);
	});
});

describe('edges of the choice and the labels', () => {
	/** A plain 2D film and a copy without chapters: no angle, no view. */
	function plainPair(): TrackView[] {
		return [
			createTrack({
				id: 'trk_1',
				index: 1,
				source_ref: '00800.mpls',
				title_class: 'primary',
				expected_duration_seconds: 6000
			}),
			createTrack({
				id: 'trk_2',
				index: 2,
				source_ref: '00801.mpls',
				title_class: 'subset',
				title_class_ref: '00800.mpls',
				excluded: true,
				expected_duration_seconds: 5900
			})
		];
	}

	it('drops the difference when the pick has no length', () => {
		const set = setOf(plainPair());
		set.members[0].row.durationSeconds = null;
		expect(versionLine(set, set.members[1])).toBe('Same film');
	});

	it('names the one kept version without chips when it has neither angle nor view', () => {
		expect(versionSummary(setOf(plainPair()))).toMatch(/^2 versions of the film: keeping #1 \d/);
	});
});
