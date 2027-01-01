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
				duration_seconds: null,
				expected_duration_seconds: 9807,
				excluded: true
			})
		]);
		const onAngle2 = twin.members.find((m) => m.row.index === 4)!;
		expect(targets(viewChoices(twin, onAngle2))).toEqual([
			['3d', 4],
			['2d', 9]
		]);
	});
	describe('another cut of the film', () => {
		const cut = (index: number, ref: string, over: Partial<TrackView>) =>
			createTrack({
				id: `c${index}`,
				index,
				source_ref: ref,
				title_class_ref: '00800.mpls',
				duration_seconds: null,
				expected_duration_seconds: 7200,
				excluded: true,
				...over
			});
		// A 3D film, its 2D twin, and a cut with an intro in both views: the classifier points all three at the film.
		const withIntroCut = () =>
			setOf([
				cut(0, '00801.mpls', { title_class: 'view', expected_duration_seconds: 7260 }),
				cut(1, '00800.mpls', { title_class: 'primary', title_class_ref: null, stereo_3d: true, excluded: false }),
				cut(2, '00802.mpls', { title_class: 'view' }),
				cut(3, '00803.mpls', { title_class: 'variant', stereo_3d: true, expected_duration_seconds: 7260 })
			]);

		it('picking 2D lands on the twin that runs as long as the film', () => {
			const set = withIntroCut();
			expect(targets(viewChoices(set, set.members[0]))).toEqual([
				['3d', 1],
				['2d', 2]
			]);
		});
		it('offers no angle choice on a disc with no angles, and lists the other cut with the other versions', () => {
			const set = withIntroCut();
			const twin = set.members.find((m) => m.row.index === 2)!;
			expect(targets(angleChoices(set, twin))).toEqual([[1, 2]]);
			expect(otherMembers(set).map((m) => m.row.index)).toEqual([0, 3]);
		});
		it('offers each angle once when a shorter copy has angles of its own', () => {
			const set = setOf([
				cut(0, '00800.mpls:1', { title_class: 'primary', title_class_ref: null, excluded: false }),
				cut(1, '00800.mpls:2', { title_class: 'angle', title_class_ref: '00800.mpls:1' }),
				cut(2, '00810.mpls:1', {
					title_class: 'subset',
					title_class_ref: '00800.mpls:1',
					expected_duration_seconds: 7100
				}),
				cut(3, '00810.mpls:2', {
					title_class: 'angle',
					title_class_ref: '00800.mpls:1',
					expected_duration_seconds: 7100
				})
			]);
			expect(targets(angleChoices(set, set.members[0]))).toEqual([
				[1, 0],
				[2, 1]
			]);
			expect(otherMembers(set).map((m) => m.row.index)).toEqual([2, 3]);
		});
		it("keeps a title on the grid when its length or the film's is not known, or is a second off", () => {
			const lengths = (film: number | null, twin: number | null) =>
				setOf([
					cut(0, '00800.mpls', {
						title_class: 'primary',
						title_class_ref: null,
						stereo_3d: true,
						excluded: false,
						expected_duration_seconds: film
					}),
					cut(1, '00802.mpls', { title_class: 'view', expected_duration_seconds: twin })
				]);
			expect(otherMembers(lengths(7200, null))).toEqual([]);
			expect(otherMembers(lengths(null, 7200))).toEqual([]);
			expect(otherMembers(lengths(7200, 7202))).toEqual([]);
			expect(otherMembers(lengths(7200, 7203)).map((m) => m.row.index)).toEqual([1]);
		});
		it('stands a playlist without angles as angle 1 beside its second angle', () => {
			const set = setOf([
				cut(0, '00800.mpls', { title_class: 'primary', title_class_ref: null, excluded: false }),
				cut(1, '00800.mpls:2', { title_class: 'angle' }),
				cut(2, '00802.mpls', { title_class: 'view', stereo_3d: true })
			]);
			expect(targets(angleChoices(set, set.members[1]))).toEqual([
				[1, 0],
				[2, 1]
			]);
			expect(targets(viewChoices(set, set.members[0]))).toEqual([
				['2d', 0],
				['3d', 2]
			]);
			const secondAnglePicked = setOf([
				cut(0, '00800.mpls:2', { title_class: 'primary', title_class_ref: null, excluded: false }),
				cut(1, '00801.mpls', { title_class: 'angle', title_class_ref: '00800.mpls:2' })
			]);
			expect(targets(angleChoices(secondAnglePicked, secondAnglePicked.members[0]))).toEqual([
				[1, 1],
				[2, 0]
			]);
		});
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
		expect(versionLine(set, by(7))).toBe('Same film plus a short extra, 0:45 longer');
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
		expect(versionLine(same, same.members[2])).toBe('Same film plus a short extra');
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
