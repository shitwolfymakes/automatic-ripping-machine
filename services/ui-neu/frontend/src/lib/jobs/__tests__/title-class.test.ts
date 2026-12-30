import { describe, it, expect } from 'vitest';
import {
	familyHeading,
	isRawStream,
	keptReasonText,
	manualEdits,
	refIndexOf,
	refText,
	notContentText,
	ripCountText,
	ripCountsLine,
	sourceName,
	summaryLine,
	titleClassLabel,
	toneClass,
	NOT_LISTED_LABEL,
	titleWithYear
} from '../title-class';
import { groupTitles, titleSummary } from '../title-groups';
import { plan } from '$lib/__fixtures__/job';
import { johnWickTracks } from '../../__fixtures__/john-wick';
import { bladeRunnerTracks } from '../../__fixtures__/version-sets';

const idx = (ref: string) => (ref === '0' ? 0 : null);

describe('refIndexOf / refText', () => {
	it('maps a source_ref to the row number, else null', () => {
		const lookup = refIndexOf([{ source_ref: 'a', index: 7 }]);
		expect(lookup('a')).toBe(7);
		expect(lookup('zz')).toBeNull();
	});
	it('names the row, the raw ref, or an unknown title', () => {
		expect(refText('0', idx)).toBe('#0');
		expect(refText('9', idx)).toBe('title 9');
		expect(refText(null, idx)).toBe('another title');
		expect(refText(undefined, idx)).toBe('another title');
	});
});

describe('isRawStream', () => {
	it.each([
		[{ source_file: '00294.m2ts', playlist_name: null }, true],
		[{ source_file: '00294.M2TS' }, true],
		[{ source_file: '00294.m2ts', playlist_name: 'FPL_MainFeature' }, false],
		[{ source_file: '00801.mpls' }, false],
		[{ source_file: null }, false],
		[{}, false]
	])('%j -> %s', (t, want) => {
		expect(isRawStream(t)).toBe(want);
	});
});

describe('titleClassLabel', () => {
	const label = (o: object) => titleClassLabel(o as never, idx);
	it('has no label for a primary, a missing class or an unknown one', () => {
		expect(label({ title_class: 'primary' })).toBeNull();
		expect(label({ title_class: null })).toBeNull();
		expect(label({})).toBeNull();
	});
	it('an edition title carries no class label: the Edition column names it', () => {
		expect(label({ title_class: 'edition', duration_seconds: 9702 })).toBeNull();
		expect(label({ title_class: 'edition' })).toBeNull();
	});
	it('labels a copy, telling a stream file from a playlist', () => {
		expect(label({ title_class: 'duplicate', title_class_ref: '0', source_file: '1.m2ts' })).toEqual({
			text: 'Copy of #0 (stream file)',
			tone: 'muted'
		});
		expect(label({ title_class: 'duplicate', title_class_ref: '0', playlist_name: 'FPL_Copy' })).toEqual({
			text: 'Copy of #0',
			tone: 'muted'
		});
	});
	it('labels a decoy and a variant, falling back for an unknown ref', () => {
		expect(label({ title_class: 'decoy', title_class_ref: '0' })?.text).toBe('Decoy playlist of #0');
		expect(label({ title_class: 'variant', title_class_ref: '0' })?.text).toBe('#0 plus a short extra');
		expect(label({ title_class: 'decoy', title_class_ref: '5' })?.text).toBe('Decoy playlist of title 5');
	});
});

describe('titleClassLabel for the version classes', () => {
	const label = (o: object) => titleClassLabel(o as never, idx);
	it('names the angle number and the title it is an angle of', () => {
		expect(label({ title_class: 'angle', title_class_ref: '0', source_ref: '00334.mpls:2' })).toEqual({
			text: 'Angle 2 of #0',
			tone: 'muted'
		});
	});
	it('names an angle with no number in its ref by the title alone', () => {
		expect(label({ title_class: 'angle', title_class_ref: '0', source_ref: '00334.mpls' })?.text).toBe(
			'Other angle of #0'
		);
	});
	it('names a shorter cut', () => {
		expect(label({ title_class: 'subset', title_class_ref: '0' })).toEqual({
			text: 'Shorter cut of #0',
			tone: 'muted'
		});
	});
	it('names the dimension of a 2D/3D twin', () => {
		expect(label({ title_class: 'view', title_class_ref: '0', stereo_3d: true })?.text).toBe('3D version of #0');
		expect(label({ title_class: 'view', title_class_ref: '0', stereo_3d: false })?.text).toBe('2D version of #0');
		expect(label({ title_class: 'view', title_class_ref: '0' })?.text).toBe('2D version of #0');
	});
});

describe('NOT_LISTED_LABEL', () => {
	it('says the title is not on the list', () => {
		expect(NOT_LISTED_LABEL).toBe("Not in MakeMKV's list");
	});
});

describe('toneClass', () => {
	it('is the info chip class for an info label and nothing for a plain one', () => {
		expect(toneClass({ text: 'Edition', tone: 'info' })).toBe('chip-info');
		expect(toneClass({ text: 'Copy of #0', tone: 'muted' })).toBe('');
		expect(toneClass({ text: 'Edition', tone: 'info' }, 'badge')).toBe('badge-info');
	});
});

describe('sourceName', () => {
	it('shows the whole ref of an angle, so two angles of one playlist differ', () => {
		const t = { output_path: null, playlist_name: null, source_file: '00334.mpls', source_ref: '00334.mpls:2' };
		expect(sourceName(t)).toBe('00334.mpls:2');
		expect(sourceName({ ...t, playlist_name: 'FPL_MainFeature' })).toBe('00334.mpls:2');
		expect(sourceName({ ...t, output_path: 'o.mkv' })).toBe('o.mkv');
	});

	it("prefers the ripped file, then the disc's file with the disc's playlist name, then the ref", () => {
		const all = { output_path: 'o.mkv', playlist_name: 'FPL_MainFeature', source_file: '00800.mpls', source_ref: '3' };
		expect(sourceName(all)).toBe('o.mkv');
		expect(sourceName({ ...all, output_path: '' })).toBe('00800.mpls (FPL_MainFeature)');
		expect(sourceName({ ...all, output_path: null, playlist_name: null })).toBe('00800.mpls');
		expect(sourceName({ ...all, output_path: null, source_file: null })).toBe('3 (FPL_MainFeature)');
		expect(sourceName({ output_path: null, playlist_name: null, source_file: null, source_ref: '3' })).toBe('3');
	});
});

describe('ripCountText', () => {
	it('reads what rips out of the titles MakeMKV can rip, with the size', () => {
		const single = plan('per_title', { titles: 1, disc_titles: 6, size_bytes: 9_550_301_184 });
		expect(ripCountText(single)).toBe('1 of 6, about 8.9 GB');
	});
	it('leaves the size off when none is known', () => {
		expect(ripCountText(plan('per_title', { titles: 1, disc_titles: 6, size_bytes: null }))).toBe('1 of 6');
	});
});

describe('the summary line of a single-titles plan', () => {
	const s = titleSummary(groupTitles(johnWickTracks()));
	it('states the plan, and nothing to rip when nothing is ticked', () => {
		expect(summaryLine(s, { rip_plan: plan('per_title', { titles: 2 }) })[1]).toBe('2 to rip, about 40 GB');
		expect(summaryLine(s, { rip_plan: plan('per_title', { titles: 0 }) }).join()).not.toContain('to rip');
	});
});

describe('a disc whose every title rips', () => {
	const s = titleSummary(groupTitles(johnWickTracks()));
	it('counts the whole disc on the Rip line', () => {
		expect(ripCountText(plan('mkv_all'))).toBe('4 titles, about 40 GB');
		expect(ripCountText(plan('mkv_all', { titles: 1, size_bytes: null }))).toBe('1 title');
	});
	it('says what rips and what is transcoded on the summary line', () => {
		const line = summaryLine(s, { rip_plan: plan('mkv_all') });
		expect(line.slice(1, 3)).toEqual(['4 to rip, about 40 GB', '10 to transcode']);
		expect(line.at(-1)).toBe('303 left out: 298 decoys, 3 copies, 2 not content');
		expect(summaryLine(s, { rip_invocation: 'mkv_all' })[1]).toBe('10 to transcode');
		expect(summaryLine({ ...s, toRip: 0 }, { rip_invocation: 'mkv_all' })[1]).toBe('1 other version of the film');
	});
});

describe('ripCountsLine', () => {
	it('names each rip status a title is in, leaving out the empty ones', () => {
		expect(ripCountsLine({ ripped: 2, ripping: 1, waiting: 3, failed: 0 })).toBe('2 ripped, 1 ripping, 3 waiting');
		expect(ripCountsLine({ ripped: 0, ripping: 0, waiting: 0, failed: 1 })).toBe('1 failed');
	});
	it('is empty when no title is in any', () => {
		expect(ripCountsLine({ ripped: 0, ripping: 0, waiting: 0, failed: 0 })).toBe('');
	});
});

describe('review card copy on the John Wick disc', () => {
	const tracks = johnWickTracks();
	const groups = groupTitles(tracks);
	const refIndex = refIndexOf(tracks);
	const film = tracks.find((t) => t.index === 1)!;
	const familyOf = (kind: string, group = 'feature') =>
		groups.find((g) => g.key === group)!.families.find((f) => f.kind === kind)!;

	it('keptReasonText names the reason for each source', () => {
		expect(keptReasonText(film, 299)).toBe(
			'Kept out of 299 playlists with the same clips, because MakeMKV lists it first.'
		);
		const as = (title_class_reason: never) => keptReasonText({ title_class_reason }, 299);
		expect(as('playlist_name' as never)).toBe(
			'Kept out of 299 playlists with the same clips, because the disc names it.'
		);
		expect(as('thediscdb' as never)).toBe(
			'Kept out of 299 playlists with the same clips, because TheDiscDB names it the film.'
		);
		expect(as('operator' as never)).toBe('Chosen by you.');
		expect(as(null as never)).toBeNull();
		expect(as('someday' as never)).toBeNull();
	});

	it('titleWithYear puts the year after the title and names an untitled one', () => {
		expect(titleWithYear('Blade Runner', 1982)).toBe('Blade Runner (1982)');
		expect(titleWithYear('Blade Runner', null)).toBe('Blade Runner');
		expect(titleWithYear(null, 1982)).toBe('Untitled (1982)');
		expect(titleWithYear('', undefined)).toBe('Untitled');
	});

	it('keptReasonText gives no reason to a kept title with no decoys', () => {
		expect(keptReasonText(film, 1)).toBeNull();
		expect(keptReasonText({ title_class_reason: 'operator' }, 1)).toBeNull();
		expect(keptReasonText(film, 2)).toBe(
			'Kept out of 2 playlists with the same clips, because MakeMKV lists it first.'
		);
	});

	it('summaryLine states the counts and leaves out zeros', () => {
		expect(summaryLine(titleSummary(groups), {})).toEqual([
			'314 titles on the disc',
			'10 to rip, about 44.1 GB',
			'1 other version of the film',
			'303 skipped: 298 decoys, 3 copies, 2 not content'
		]);
		expect(
			summaryLine(
				{
					total: 1,
					toRip: 0,
					toRipBytes: 0,
					otherVersions: 0,
					decoys: 0,
					copies: 0,
					notContent: 0,
					skipped: 0
				},
				{}
			)
		).toEqual(['1 title on the disc']);
		expect(
			summaryLine(
				{
					total: 2,
					toRip: 2,
					toRipBytes: 0,
					otherVersions: 0,
					decoys: 0,
					copies: 0,
					notContent: 0,
					skipped: 0
				},
				{}
			)
		).toEqual(['2 titles on the disc', '2 to rip']);
		const left = {
			total: 3,
			toRip: 1,
			toRipBytes: 0,
			otherVersions: 0,
			decoys: 0,
			copies: 1,
			notContent: 1,
			skipped: 2
		};
		expect(summaryLine(left, {})).toEqual(['3 titles on the disc', '1 to rip', '2 skipped: 1 copy, 1 not content']);
		expect(summaryLine({ ...left, decoys: 1, copies: 0, notContent: 0, skipped: 1 }, {})).toEqual([
			'3 titles on the disc',
			'1 to rip',
			'1 skipped: 1 decoy'
		]);
	});

	it('familyHeading words each family from its data', () => {
		expect(familyHeading(familyOf('versions'))).toEqual({
			title: '1 other version of the film',
			reason: 'one with a 1:00 copy disclaimer in front. Not ripped: one per film'
		});
		expect(familyHeading(familyOf('left-out'))).toEqual({
			title: '298 decoy playlists and 2 copies of #1',
			reason: 'Never ripped'
		});
		expect(familyHeading(familyOf('left-out', 'extras'))).toEqual({
			title: '1 copy of #132',
			reason: 'Never ripped'
		});
	});

	it('the versions reason falls back without a usable name and follows the tick', () => {
		const f = familyOf('versions');
		const nameless = { ...f, members: [{ ...f.members[0], playlist_name: null, excluded: false }] };
		expect(familyHeading(nameless).reason).toBe('one with 1:00 extra in front. Ripped: every version');
		const timeless = { ...f, members: [{ ...f.members[0], expected_duration_seconds: null }] };
		expect(familyHeading(timeless).reason).toBe('one with a copy disclaimer in front. Not ripped: one per film');
		expect(familyHeading({ ...timeless, members: [{ ...timeless.members[0], playlist_name: null }] }).reason).toBe(
			'one with an extra in front. Not ripped: one per film'
		);
	});

	describe('the versions reason names each member by its class', () => {
		const family = () =>
			groupTitles(bladeRunnerTracks())
				.find((g) => g.key === 'feature')!
				.families.find((f) => f.kind === 'versions')!;
		const only = (classes: string[]) => {
			const f = family();
			return { ...f, members: f.members.filter((m) => classes.includes(m.title_class as string)) };
		};

		it('lists the angles, the other view, the shorter cut and the longer cut of the 3D disc', () => {
			expect(familyHeading(family()).reason).toBe(
				'2 other angles, the film in 2D, a 1:49 shorter cut and one with 0:45 extra in front. Not ripped: one per film'
			);
		});
		it('one angle, and a 3D twin of a 2D film', () => {
			const f = only(['view']);
			expect(familyHeading({ ...f, members: [f.members[0]] }).reason).toBe('the film in 2D. Not ripped: one per film');
			expect(familyHeading({ ...f, members: [{ ...f.members[0], stereo_3d: true }] }).reason).toBe(
				'the film in 3D. Not ripped: one per film'
			);
			const angles = only(['angle']);
			expect(familyHeading({ ...angles, members: [angles.members[0]] }).reason).toBe(
				'another angle. Not ripped: one per film'
			);
		});
		it('a shorter cut without a known gap, and several of them', () => {
			const f = only(['subset']);
			const cut = f.members[0];
			expect(familyHeading({ ...f, members: [{ ...cut, expected_duration_seconds: null }] }).reason).toBe(
				'a shorter cut. Not ripped: one per film'
			);
			expect(familyHeading({ ...f, members: [cut, { ...cut, id: 'x' }] }).reason).toBe(
				'2 shorter cuts. Not ripped: one per film'
			);
		});
	});

	it('notContentText names loops and repeats', () => {
		const by = (i: number) => tracks.find((t) => t.index === i)!;
		expect(notContentText(by(0), refIndex)).toEqual({ title: 'Loop', detail: 'One short clip played over and over' });
		expect(notContentText(by(222), refIndex)).toEqual({
			title: 'Repeat',
			detail: 'Its video is already in #132'
		});
		expect(notContentText({ title_class: 'duplicate', title_class_ref: '00709.mpls' }, refIndex)).toEqual({
			title: 'Copy',
			detail: 'Same clips as #222'
		});
	});
});

describe('manualEdits', () => {
	it('lists the tick and the category when the operator set them by hand', () => {
		expect(manualEdits({ identity_provenance: { role: 'manual', excluded: 'manual' } })).toEqual(['excluded', 'role']);
	});

	it('ignores the kept-title pick and fields a source set', () => {
		expect(manualEdits({ identity_provenance: { title_class: 'manual', excluded: 'tmdb', title: 'manual' } })).toEqual(
			[]
		);
		expect(manualEdits({ identity_provenance: null })).toEqual([]);
	});
});
