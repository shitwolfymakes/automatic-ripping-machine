import { describe, it, expect } from 'vitest';
import {
	DECOY_GROUP_MIN,
	decoyGroupText,
	familyHeading,
	groupDecoys,
	isDecoyGroup,
	isRawStream,
	keptReasonText,
	refIndexOf,
	refText,
	notContentText,
	sourceName,
	summaryLine,
	titleClassLabel,
	NOT_LISTED_LABEL
} from '../title-class';
import type { TitleClass } from '$lib/types/api.gen';
import { groupTitles, titleSummary } from '../title-groups';
import { johnWickTracks } from './fixtures/john-wick';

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
		[{ source_file: '00294.m2ts', playlist_name: '00801.mpls' }, false],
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
	it('labels an edition with its length, else bare', () => {
		expect(label({ title_class: 'edition', duration_seconds: 8020 })).toEqual({
			text: 'Edition (2h 13m 40s)',
			tone: 'info'
		});
		expect(label({ title_class: 'edition', expected_duration_seconds: 60 })).toEqual({
			text: 'Edition (1m 0s)',
			tone: 'info'
		});
		expect(label({ title_class: 'edition' })).toEqual({ text: 'Edition', tone: 'info' });
	});
	it('labels a copy, telling a stream file from a playlist', () => {
		expect(label({ title_class: 'duplicate', title_class_ref: '0', source_file: '1.m2ts' })).toEqual({
			text: 'Copy of #0 (stream file)',
			tone: 'muted'
		});
		expect(label({ title_class: 'duplicate', title_class_ref: '0', playlist_name: '2.mpls' })).toEqual({
			text: 'Copy of #0',
			tone: 'muted'
		});
	});
	it('labels a decoy and a variant, falling back for an unknown ref', () => {
		expect(label({ title_class: 'decoy', title_class_ref: '0' })?.text).toBe('Decoy playlist of #0');
		expect(label({ title_class: 'variant', title_class_ref: '0' })?.text).toBe('#0 with an extra clip');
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

describe('sourceName', () => {
	it('shows the whole ref of an angle, so two angles of one playlist differ', () => {
		const t = { output_path: null, playlist_name: null, source_file: '00334.mpls', source_ref: '00334.mpls:2' };
		expect(sourceName(t)).toBe('00334.mpls:2');
		expect(sourceName({ ...t, playlist_name: 'FPL_MainFeature' })).toBe('00334.mpls:2');
		expect(sourceName({ ...t, output_path: 'o.mkv' })).toBe('o.mkv');
	});

	it('prefers the ripped file, then the playlist, the stream file, the ref', () => {
		const all = { output_path: 'o.mkv', playlist_name: 'p.mpls', source_file: 's.m2ts', source_ref: '3' };
		expect(sourceName(all)).toBe('o.mkv');
		expect(sourceName({ ...all, output_path: '' })).toBe('p.mpls');
		expect(sourceName({ ...all, output_path: null, playlist_name: null })).toBe('s.m2ts');
		expect(sourceName({ output_path: null, playlist_name: null, source_file: null, source_ref: '3' })).toBe('3');
	});
});

describe('decoyGroupText', () => {
	it('says unticked, or how many are ticked, and pluralises', () => {
		expect(decoyGroupText(298, 0, '#0')).toBe('298 decoy playlists of #0 (unticked)');
		expect(decoyGroupText(3, 2, '#0')).toBe('3 decoy playlists of #0 (2 ticked)');
		expect(decoyGroupText(1, 0, '#0')).toBe('1 decoy playlist of #0 (unticked)');
	});
});

describe('groupDecoys', () => {
	const row = (n: number, titleClass: TitleClass | null, classRef: string | null = null) => ({
		n,
		titleClass,
		classRef,
		sourceRef: String(n)
	});
	it('exports a threshold of 3', () => {
		expect(DECOY_GROUP_MIN).toBe(3);
	});
	it('leaves rows alone below the threshold', () => {
		const rows = [row(0, 'primary'), row(1, 'decoy', '0'), row(2, 'decoy', '0')];
		expect(groupDecoys(rows, 3)).toEqual(rows);
	});
	it('collapses at the threshold into one group right after the title it copies', () => {
		const rows = [
			row(0, 'primary'),
			row(1, 'decoy', '0'),
			row(2, 'edition'),
			row(3, 'decoy', '0'),
			row(4, 'decoy', '0')
		];
		const out = groupDecoys(rows, 3);
		expect(out).toHaveLength(3);
		expect(out[0]).toBe(rows[0]);
		expect(isDecoyGroup(out[1])).toBe(true);
		expect(out[1]).toMatchObject({ ref: '0', members: [rows[1], rows[3], rows[4]] });
		expect(out[2]).toBe(rows[2]);
		expect(isDecoyGroup(out[0])).toBe(false);
	});
	it('puts a group last when the title it copies is not a row, and keeps groups per ref', () => {
		const rows = [
			row(1, 'decoy', '9'),
			row(2, 'decoy', '9'),
			row(3, 'decoy', '9'),
			row(4, 'primary'),
			row(5, 'decoy', null)
		];
		const out = groupDecoys(rows, 3);
		expect(out.map((o) => (isDecoyGroup(o) ? `g${o.ref}` : o.n))).toEqual([4, 5, 'g9']);
	});
});

describe('variant label', () => {
	const label = (o: object) => titleClassLabel(o as never, idx);
	it('adds the name the disc gives the variant', () => {
		expect(
			label({ title_class: 'variant', title_class_ref: '0', playlist_name: 'SPBD Copy Disclaimer Playlist' })?.text
		).toBe('#0 with an extra clip; the disc names it SPBD Copy Disclaimer Playlist');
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
	});

	it('summaryLine states the counts and leaves out zeros', () => {
		expect(summaryLine(titleSummary(groups))).toEqual([
			'314 titles on the disc',
			'10 to rip, about 44.1 GB',
			'1 other version of the film',
			'303 skipped: 298 decoys, 3 copies, 2 not content'
		]);
		expect(
			summaryLine({
				total: 1,
				toRip: 0,
				toRipBytes: 0,
				otherVersions: 0,
				decoys: 0,
				copies: 0,
				notContent: 0,
				skipped: 0
			})
		).toEqual(['1 title on the disc']);
	});

	it('familyHeading words each family from its data', () => {
		expect(familyHeading(familyOf('versions'))).toEqual({
			title: '1 other version of the film',
			reason: 'with a 1:00 copy disclaimer in front. Not ripped: one per film'
		});
		expect(familyHeading(familyOf('skipped'))).toEqual({
			title: '298 decoy playlists and 2 copies',
			reason: 'Never ripped'
		});
		expect(familyHeading(familyOf('copies', 'extras'))).toEqual({
			title: '1 copy of #132',
			reason: 'the same clips in the same order. Never ripped'
		});
	});

	it('the versions reason falls back without a usable name and follows the tick', () => {
		const f = familyOf('versions');
		const nameless = { ...f, members: [{ ...f.members[0], playlist_name: null, excluded: false }] };
		expect(familyHeading(nameless).reason).toBe('with 1:00 extra in front. Ripped: every version');
	});

	it('notContentText names loops and repeats', () => {
		const by = (i: number) => tracks.find((t) => t.index === i)!;
		expect(notContentText(by(0), refIndex)).toEqual({ title: 'Loop', detail: 'One short clip played over and over' });
		expect(notContentText(by(222), refIndex)).toEqual({
			title: 'Repeated clip',
			detail: 'One clip that #132 already plays'
		});
	});
});
