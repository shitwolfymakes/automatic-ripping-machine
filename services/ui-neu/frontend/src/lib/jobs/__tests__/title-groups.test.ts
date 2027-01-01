import { describe, it, expect } from 'vitest';
import type { TrackView } from '$lib/types/api.gen';
import { groupTitles, titleSummary } from '../title-groups';
import { johnWickTracks } from '../../__fixtures__/john-wick';

function plain(index: number, category: 'main' | 'extra', over: Partial<TrackView> = {}): TrackView {
	return {
		id: `t${index}`,
		job_id: 'j',
		kind: 'video_title',
		index,
		source_ref: `0000${index}.mpls`,
		status: 'queued',
		output_path: null,
		size_bytes: null,
		duration_seconds: null,
		attempts: 0,
		last_error: null,
		category,
		excluded: false,
		...over
	};
}

describe('groupTitles', () => {
	it('john wick: groups and counts', () => {
		const [feature, extras, notContent] = groupTitles(johnWickTracks());
		expect([feature.key, extras.key, notContent.key]).toEqual(['feature', 'extras', 'not-content']);
		expect([feature.total, feature.ripping]).toEqual([302, 1]);
		expect([extras.total, extras.ripping]).toEqual([10, 9]);
		expect([notContent.total, notContent.ripping]).toEqual([2, 0]);
		expect(notContent.kept.map((t) => t.index)).toEqual([0, 222]);
		expect(notContent.families).toEqual([]);
	});

	it('john wick: summary', () => {
		const s = titleSummary(groupTitles(johnWickTracks()));
		expect(s).toMatchObject({
			total: 314,
			toRip: 10,
			otherVersions: 1,
			decoys: 298,
			copies: 3,
			notContent: 2,
			skipped: 303
		});
		expect(s.toRipBytes).toBe(
			33264433152 +
				1145456640 +
				3622416384 +
				2837256192 +
				1501310976 +
				1259433984 +
				1525641216 +
				1422839808 +
				364836864 +
				366458880
		);
	});

	it('john wick: the film is the first feature row', () => {
		const [feature, extras] = groupTitles(johnWickTracks());
		expect(feature.kept[0].index).toBe(1);
		expect(feature.families.map((f) => f.kind)).toEqual(['versions', 'skipped']);
		expect(feature.families[0].members.map((t) => t.index)).toEqual([133]);
		expect(feature.families[0].set?.members.map((m) => m.kind)).toEqual(['pick', 'variant']);
		const skipped = feature.families[1];
		expect(skipped.parent.index).toBe(1);
		expect(skipped.members).toHaveLength(300);
		expect(skipped.members.filter((t) => t.title_class === 'duplicate').map((t) => t.index)).toEqual([72, 254]);
		expect(extras.families).toHaveLength(1);
		expect(extras.families[0].kind).toBe('copies');
		expect(extras.families[0].parent.index).toBe(132);
		expect(extras.families[0].members.map((t) => t.index)).toEqual([214]);
	});

	it('dvd: no classes', () => {
		const tracks = [plain(0, 'main'), plain(1, 'extra'), plain(2, 'extra', { excluded: true })];
		const [feature, extras, notContent] = groupTitles(tracks);
		expect(feature.kept.map((t) => t.index)).toEqual([0]);
		expect(extras.kept.map((t) => t.index)).toEqual([1, 2]);
		expect([feature.families, extras.families, notContent.kept]).toEqual([[], [], []]);
		expect([extras.total, extras.ripping]).toEqual([2, 1]);
	});

	it('the summary counts the actual size once a title is ripped, else the estimate', () => {
		const tracks = [
			plain(1, 'main', { title_class: 'primary', size_bytes: 5, expected_size_bytes: 9 }),
			plain(2, 'main', { title_class: 'edition', size_bytes: null, expected_size_bytes: 7 }),
			plain(3, 'main', { title_class: 'edition', size_bytes: null, expected_size_bytes: null })
		];
		expect(titleSummary(groupTitles(tracks)).toRipBytes).toBe(12);
	});

	it('a decoy that points at nothing stands as a row of its own', () => {
		const tracks = [
			plain(1, 'main', { title_class: 'primary' }),
			plain(2, 'main', { title_class: 'decoy', title_class_ref: null, excluded: true })
		];
		const [feature] = groupTitles(tracks);
		expect(feature.kept.map((t) => t.index)).toEqual([1, 2]);
		expect(feature.families).toEqual([]);
	});

	it('two features keep their own families', () => {
		const tracks = [
			plain(1, 'main', { title_class: 'primary' }),
			plain(2, 'main', { title_class: 'decoy', title_class_ref: '00001.mpls', excluded: true }),
			plain(5, 'main', { title_class: 'edition' }),
			plain(6, 'main', { title_class: 'decoy', title_class_ref: '00005.mpls', excluded: true })
		];
		const [feature] = groupTitles(tracks);
		expect(feature.kept.map((t) => t.index)).toEqual([1, 5]);
		expect(feature.families.map((f) => [f.kind, f.parent.index, f.members.map((t) => t.index)])).toEqual([
			['skipped', 1, [2]],
			['skipped', 5, [6]]
		]);
	});

	describe('on a series', () => {
		const episode = plain(1, 'extra', { title_class: 'primary' });
		const of = (index: number, title_class: TrackView['title_class'], over: Partial<TrackView> = {}) =>
			plain(index, 'extra', { title_class, title_class_ref: '00001.mpls', excluded: true, ...over });
		const rowsOf = (tracks: TrackView[]) => groupTitles(tracks, { episodes: true })[1];

		it.each(['duplicate', 'angle', 'view', 'subset', 'variant'] as const)(
			'a %s of an episode is a row of its own, since it may be an episode too',
			(title_class) => {
				const extras = rowsOf([episode, of(2, title_class)]);
				expect(extras.kept.map((t) => t.index)).toEqual([1, 2]);
				expect(extras.families).toEqual([]);
			}
		);

		it('folds only a decoy that nobody ticked or gave an episode', () => {
			const extras = rowsOf([
				episode,
				of(2, 'decoy'),
				of(3, 'decoy', { excluded: false }),
				of(4, 'decoy', { episode_number: 7 })
			]);
			expect(extras.kept.map((t) => t.index)).toEqual([1, 3, 4]);
			expect(extras.families.map((f) => [f.kind, f.members.map((t) => t.index)])).toEqual([['skipped', [2]]]);
		});

		it('leaves a film as it was: its copy and its version hang off it', () => {
			const [, extras] = groupTitles([episode, of(2, 'duplicate'), of(3, 'variant')]);
			expect(extras.kept.map((t) => t.index)).toEqual([1]);
			expect(extras.families.map((f) => f.kind)).toEqual(['versions', 'copies']);
		});
	});
});
