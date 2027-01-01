import { describe, it, expect } from 'vitest';
import { trackToRow, scanTitleToRow, nonEpisode, categoryText, rowChips, factChips } from '../review-rows';
import { EXTRA_ROLES } from '../track-roles';

const none = () => null;

describe('review-rows mappers', () => {
	it('trackToRow carries the id + editable fields', () => {
		const r = trackToRow(
			{
				id: 'trk_9',
				index: 3,
				title: 'Main',
				year: 2001,
				episode_number: 4,
				excluded: false,
				duration_seconds: 60,
				output_path: 'o.mkv',
				source_ref: 's',
				kind: 'video_title',
				category: 'extra'
			} as any,
			none
		);
		expect(r).toEqual({
			index: 3,
			durationSeconds: 60,
			sourceName: 'o.mkv',
			sourceRef: 's',
			titleClass: null,
			classRef: null,
			classLabel: null,
			sizeLabel: '-',
			trackId: 'trk_9',
			title: 'Main',
			year: 2001,
			episodeNumber: 4,
			episodeName: null,
			role: null,
			excluded: false,
			angle: null,
			stereo3d: false,
			unrippable: false,
			category: 'extra',
			versionName: null
		});
	});

	it('trackToRow reads the angle from the ref and carries 3D, unrippable, the category and the version name', () => {
		const r = trackToRow(
			{
				id: 't',
				index: 4,
				source_ref: '00334.mpls:2',
				source_file: '00334.mpls',
				stereo_3d: true,
				unrippable: true,
				title_class: 'primary',
				kind: 'video_title',
				category: 'main',
				version_name: "Director's Cut",
				expected_duration_seconds: 9807
			} as any,
			none
		);
		expect(r).toMatchObject({
			angle: 2,
			stereo3d: true,
			unrippable: true,
			category: 'main',
			versionName: "Director's Cut",
			sourceName: '00334.mpls:2'
		});
	});

	it('trackToRow falls back to the scan estimate before the rip and carries the role', () => {
		const r = trackToRow(
			{
				id: 'trk_1',
				index: 5,
				duration_seconds: null,
				expected_duration_seconds: 542,
				role: 'extra',
				source_ref: '5'
			} as any,
			none
		);
		expect(r.durationSeconds).toBe(542);
		expect(r.role).toBe('extra');
	});
	it('trackToRow falls back to source_ref when output_path is empty', () => {
		const r = trackToRow(
			{
				id: 't',
				index: 0,
				title: null,
				year: null,
				episode_number: null,
				excluded: false,
				duration_seconds: null,
				output_path: null,
				source_ref: 'B1_t00'
			} as any,
			none
		);
		expect(r.sourceName).toBe('B1_t00');
	});

	it('trackToRow carries the class, its ref and the label', () => {
		const r = trackToRow(
			{
				id: 'd',
				index: 4,
				source_ref: '4',
				source_file: '00801.mpls',
				title_class: 'decoy',
				title_class_ref: '0'
			} as any,
			(ref) => (ref === '0' ? 0 : null)
		);
		expect(r).toMatchObject({
			sourceName: '00801.mpls',
			titleClass: 'decoy',
			classRef: '0',
			classLabel: { text: 'Decoy playlist of #0', tone: 'muted' }
		});
	});

	it("scanTitleToRow names the disc's file and its playlist name", () => {
		const r = scanTitleToRow({
			index: 2,
			duration_seconds: 1,
			source_file: '00800.mpls',
			playlist_name: 'FPL_MainFeature'
		} as any);
		expect(r.sourceName).toBe('00800.mpls (FPL_MainFeature)');
	});

	it('scanTitleToRow has no trackId and blank identity (read-only row)', () => {
		const r = scanTitleToRow({ index: 2, duration_seconds: 100, source_file: 'x.mkv' } as any);
		expect(r).toEqual({
			index: 2,
			durationSeconds: 100,
			sourceName: 'x.mkv',
			sourceRef: '2',
			titleClass: null,
			classRef: null,
			classLabel: null,
			sizeLabel: '-',
			trackId: null,
			title: null,
			year: null,
			episodeNumber: null,
			episodeName: null,
			role: null,
			excluded: false,
			angle: null,
			stereo3d: false,
			unrippable: false,
			category: null,
			versionName: null
		});
	});
	it('a scanned title carries its angle and 3D flag', () => {
		const r = scanTitleToRow({ index: 2, duration_seconds: 100, angle: 2, stereo_3d: true } as any);
		expect(r).toMatchObject({ angle: 2, stereo3d: true });
	});
	it('sizes a track by its actual size, else the scan estimate', () => {
		const base = { id: 't', index: 0, source_ref: 's' };
		expect(trackToRow({ ...base, size_bytes: 2048 } as any, none).sizeLabel).toBe('2 KB');
		expect(trackToRow({ ...base, expected_size_bytes: 2048 } as any, none).sizeLabel).toBe('~2 KB');
	});
	it('sizes a scanned title by its estimate', () => {
		expect(scanTitleToRow({ index: 0, duration_seconds: 1, size_bytes: 2048 } as any).sizeLabel).toBe('~2 KB');
		expect(scanTitleToRow({ index: 0, duration_seconds: 1, size_bytes: null } as any).sizeLabel).toBe('-');
	});
	it('scanTitleToRow falls back to the title number without a source_file', () => {
		const r = scanTitleToRow({ index: 0, duration_seconds: 10 } as any);
		expect(r.sourceName).toBe('0');
	});
});

describe('nonEpisode', () => {
	it.each([
		['extra', 'Extra'],
		['trailer', 'Trailer'],
		['featurette', 'Featurette'],
		['deleted_scene', 'Deleted scene'],
		['behind_the_scenes', 'Behind the scenes'],
		['interview', 'Interview'],
		['short', 'Short']
	])('labels a %s without an episode number', (role, label) => {
		expect(nonEpisode({ role, episodeNumber: null })).toBe(label);
	});
	it.each(EXTRA_ROLES)('gives null for %s with an episode number', (role) => {
		expect(nonEpisode({ role, episodeNumber: 3 })).toBeNull();
	});
	it('gives null for a null role', () => {
		expect(nonEpisode({ role: null, episodeNumber: null })).toBeNull();
	});
	it.each(['main', 'episode'])('gives null for %s without an episode number', (role) => {
		expect(nonEpisode({ role, episodeNumber: null })).toBeNull();
	});
});

describe('categoryText', () => {
	const base = { category: null, versionName: null, titleClass: null };

	it('is null for a title with no category, and on a series', () => {
		expect(categoryText(base, false)).toBeNull();
		expect(categoryText({ ...base, category: 'extra' as const }, true)).toBeNull();
	});

	it.each([
		['main', 'Main feature'],
		['extra', 'Extra'],
		['trailer', 'Trailer'],
		['featurette', 'Featurette'],
		['deleted_scene', 'Deleted scene'],
		['behind_the_scenes', 'Behind the scenes'],
		['interview', 'Interview'],
		['short', 'Short']
	] as const)('labels the %s category', (category, text) => {
		expect(categoryText({ ...base, category }, false)).toBe(text);
	});

	it('names a version of the film by its version name, and an episode on a film by nothing', () => {
		expect(categoryText({ ...base, category: 'main', versionName: 'Theatrical 3D' }, false)).toBe('Theatrical 3D');
		expect(categoryText({ ...base, category: 'episode' as const }, false)).toBeNull();
	});

	it.each(['primary', 'edition'] as const)('labels a title of its own class %s', (titleClass) => {
		expect(categoryText({ ...base, category: 'main', titleClass }, false)).toBe('Main feature');
	});

	it.each(['duplicate', 'decoy', 'angle', 'view', 'subset', 'variant'] as const)(
		'leaves a %s to its class label',
		(titleClass) => {
			expect(categoryText({ ...base, category: 'main', titleClass }, false)).toBeNull();
		}
	);
});

describe('trackToRow category', () => {
	it('is carried for a video title only', () => {
		const t = { id: 'a', index: 0, source_ref: '1', category: 'extra' };
		expect(trackToRow({ ...t, kind: 'video_title' } as any, none).category).toBe('extra');
		expect(trackToRow({ ...t, kind: 'audio_track' } as any, none).category).toBeNull();
		expect(trackToRow({ ...t, kind: 'video_title', category: undefined } as any, none).category).toBeNull();
	});
});

describe('rowChips and factChips', () => {
	const row = (over: Record<string, unknown> = {}) => ({
		category: null,
		versionName: null,
		titleClass: null,
		angle: null,
		classLabel: null,
		stereo3d: false,
		unrippable: false,
		...over
	});

	it('gives nothing for a plain title', () => {
		expect(rowChips(row(), false)).toEqual([]);
		expect(factChips(row())).toEqual([]);
	});

	it('leads with the category text on a film, the version name for a named main title', () => {
		expect(rowChips(row({ category: 'main', versionName: 'Theatrical' }), false)).toEqual([
			{ testid: 'track-feature-label', text: 'Theatrical', tone: 'plain' }
		]);
		expect(rowChips(row({ category: 'main' }), false)[0].text).toBe(categoryText(row({ category: 'main' }), false));
	});

	it('has no category chip on a series', () => {
		expect(rowChips(row({ category: 'main' }), true)).toEqual([]);
	});

	it('has no category chip on a copy, whose class label says what it is', () => {
		expect(rowChips(row({ category: 'main', titleClass: 'duplicate' }), false)).toEqual([]);
	});

	it('names the angle when the class label does not, 3D and an unrippable title', () => {
		const chips = factChips(row({ angle: 2, stereo3d: true, unrippable: true }));
		expect(chips).toEqual([
			{ testid: 'track-angle', text: 'Angle 2', tone: 'info' },
			{ testid: 'track-3d', text: '3D', tone: 'info' },
			{ testid: 'track-unrippable', text: "MakeMKV can't rip this", tone: 'warning' }
		]);
		expect(factChips(row({ angle: 2, classLabel: { text: 'Angle 2 of 2', tone: 'info' } }))).toEqual([]);
	});

	it('puts the category chip before the fact chips', () => {
		const testids = rowChips(row({ category: 'main', stereo3d: true }), false).map((c) => c.testid);
		expect(testids).toEqual(['track-feature-label', 'track-3d']);
	});
});
