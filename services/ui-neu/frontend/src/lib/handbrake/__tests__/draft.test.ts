import { describe, it, expect } from 'vitest';
import type { TranscodePresetView } from '$lib/types/api.gen';
import {
	type Draft,
	clearsSettings,
	draftToCreate,
	draftToUpdate,
	initialDraft,
	isVaapiEncoder,
	settingsCount,
	showTabs,
	sourceBases
} from '../draft';

function preset(over: Partial<TranscodePresetView> = {}): TranscodePresetView {
	return {
		id: 't1',
		name: 'Movies',
		media_type: 'tv',
		is_builtin: false,
		tool: 'handbrake',
		preset_ref: 'Fast 1080p30',
		handbrake_settings: { common: { PictureWidth: 1280 }, encoders: { x264: { VideoPreset: 'slow' } } },
		family_bases: null,
		behaviours: null,
		imported: false,
		issues: [],
		host_notes: [],
		container: 'mp4',
		encoder: 'any_h264',
		extra_args: '--x',
		created_by_user_id: null,
		created_at: null,
		updated_at: null,
		...over
	};
}

function draft(over: Partial<Draft> = {}): Draft {
	return { ...initialDraft(null), ...over };
}

describe('initialDraft', () => {
	it('starts a new preset on HandBrake defaults with nothing stored', () => {
		expect(initialDraft(null)).toEqual({
			name: '',
			media_type: 'movie',
			tool: 'handbrake',
			preset_ref: null,
			container: 'mkv',
			encoder: 'preset',
			extra_args: '',
			settings: { common: {}, encoders: {} },
			family_bases: null,
			behaviours: { deinterlace: null, hw_decode: null, ten_bit: null, language_lists: null },
			imported: false
		});
	});

	it('carries the family bases, the behaviours and the imported flag of an existing preset', () => {
		const d = initialDraft(
			preset({
				family_bases: { nvenc_h264: 'H.264 NVENC 1080p' },
				behaviours: { deinterlace: 'always', hw_decode: null, ten_bit: 'require_10bit', language_lists: 'leave' },
				imported: true
			})
		);
		expect(d.family_bases).toEqual({ nvenc_h264: 'H.264 NVENC 1080p' });
		expect(d.behaviours).toEqual({
			deinterlace: 'always',
			hw_decode: null,
			ten_bit: 'require_10bit',
			language_lists: 'leave'
		});
		expect(d.imported).toBe(true);
	});
});

describe('sourceBases', () => {
	const stored = { nvenc_h265: 'H.265 NVENC 1080p' };
	const source = preset({ preset_ref: 'H.265 MKV 1080p30', family_bases: stored });

	it('keeps the source bases while the draft is on the source base preset', () => {
		expect(sourceBases(draft({ preset_ref: 'H.265 MKV 1080p30' }), source).family_bases).toEqual(stored);
	});

	it('drops them once the base preset moves elsewhere, so ARM fills the stock ones', () => {
		expect(
			sourceBases(draft({ preset_ref: 'H.265 MKV 2160p60 4K', family_bases: stored }), source).family_bases
		).toBeNull();
		expect(sourceBases(draft({ preset_ref: null, family_bases: stored }), source).family_bases).toBeNull();
	});

	it('has nothing to keep for a draft with no source', () => {
		expect(sourceBases(draft({ preset_ref: 'H.265 MKV 1080p30', family_bases: stored }), null).family_bases).toBeNull();
	});

	it('reads a null behaviours view as Inherit on both', () => {
		expect(initialDraft(preset({ behaviours: null })).behaviours).toEqual({
			deinterlace: null,
			hw_decode: null,
			ten_bit: null,
			language_lists: null
		});
		expect(initialDraft(preset({ behaviours: { deinterlace: 'off' } })).behaviours).toEqual({
			deinterlace: 'off',
			hw_decode: null,
			ten_bit: null,
			language_lists: null
		});
	});

	it('copies an existing preset, null extra args as empty text', () => {
		const d = initialDraft(preset({ extra_args: null }));
		expect(d).toMatchObject({ name: 'Movies', media_type: 'tv', preset_ref: 'Fast 1080p30', encoder: 'any_h264' });
		expect(d.extra_args).toBe('');
		expect(d.settings).toEqual({ common: { PictureWidth: 1280 }, encoders: { x264: { VideoPreset: 'slow' } } });
	});

	it('fills missing settings sections', () => {
		expect(initialDraft(preset({ handbrake_settings: null })).settings).toEqual({ common: {}, encoders: {} });
		expect(initialDraft(preset({ handbrake_settings: { common: { A: 1 } } })).settings).toEqual({
			common: { A: 1 },
			encoders: {}
		});
	});
});

describe('draftToCreate / draftToUpdate', () => {
	it('creates with every field and the settings payload', () => {
		const d = draft({ name: 'N', extra_args: '--y', settings: { common: { A: 1 }, encoders: {} } });
		expect(draftToCreate(d)).toEqual({
			name: 'N',
			media_type: 'movie',
			tool: 'handbrake',
			preset_ref: null,
			container: 'mkv',
			encoder: 'preset',
			extra_args: '--y',
			handbrake_settings: { common: { A: 1 }, encoders: {} },
			family_bases: null,
			behaviours: { deinterlace: null, hw_decode: null, ten_bit: null, language_lists: null },
			imported: false
		});
	});

	it('saves the behaviours with a null for Inherit', () => {
		const d = draft({
			behaviours: { deinterlace: 'always', hw_decode: null, ten_bit: 'require_10bit', language_lists: 'leave' }
		});
		expect(draftToUpdate(d).behaviours).toEqual({
			deinterlace: 'always',
			hw_decode: null,
			ten_bit: 'require_10bit',
			language_lists: 'leave'
		});
		expect(draftToCreate(d).behaviours).toEqual({
			deinterlace: 'always',
			hw_decode: null,
			ten_bit: 'require_10bit',
			language_lists: 'leave'
		});
	});

	it('creates an imported preset as imported, and updates without the flag', () => {
		expect(draftToCreate(draft({ imported: true })).imported).toBe(true);
		expect(draftToUpdate(draft({ imported: true }))).not.toHaveProperty('imported');
	});

	it('leaves the stored bases out of an update on HandBrake, and clears them for another tool', () => {
		const bases = { nvenc_h264: 'H.264 NVENC 1080p' };
		expect(draftToUpdate(draft({ family_bases: bases }))).not.toHaveProperty('family_bases');
		expect(draftToUpdate(draft({ tool: 'abcde', family_bases: bases })).family_bases).toBeNull();
		expect(draftToCreate(draft({ tool: 'none', family_bases: bases })).family_bases).toBeNull();
	});

	it('creates with the bases it carries on HandBrake', () => {
		const bases = { nvenc_h264: 'H.264 NVENC 1080p' };
		expect(draftToCreate(draft({ family_bases: bases })).family_bases).toEqual(bases);
	});

	it('sends null settings once everything is cleared (Review Focus 2)', () => {
		const d = draft({ settings: { common: {}, encoders: { x264: {} } }, extra_args: '' });
		expect(draftToUpdate(d).handbrake_settings).toBeNull();
		expect(draftToUpdate(d).extra_args).toBeNull();
	});

	it('updates without media_type', () => {
		expect(draftToUpdate(draft())).not.toHaveProperty('media_type');
	});

	it('sends no settings when the tabs do not apply', () => {
		const stored = { common: { A: 1 }, encoders: {} };
		expect(draftToCreate(draft({ tool: 'abcde', settings: stored })).handbrake_settings).toBeNull();
		expect(draftToUpdate(draft({ encoder: 'vaapi_h264', settings: stored })).handbrake_settings).toBeNull();
	});
});

describe('settingsCount', () => {
	it('counts common keys and every block key', () => {
		expect(settingsCount({ common: { A: 1, B: 2 }, encoders: { x264: { C: 1 }, x265: { C: 1, D: 2 } } })).toBe(5);
		expect(settingsCount(null)).toBe(0);
		expect(settingsCount({})).toBe(0);
	});
});

describe('showTabs', () => {
	it('is HandBrake with a non-VAAPI encoder', () => {
		expect(showTabs(draft({ encoder: 'any_h264' }))).toBe(true);
		expect(showTabs(draft({ encoder: 'vaapi_h265' }))).toBe(false);
		expect(showTabs(draft({ tool: 'abcde' }))).toBe(false);
	});
});

describe('isVaapiEncoder and clearsSettings', () => {
	it('detects VAAPI catalog ids', () => {
		expect(isVaapiEncoder('vaapi_av1')).toBe(true);
		expect(isVaapiEncoder('any_h264')).toBe(false);
	});

	it('warns only when hidden tabs would drop stored settings', () => {
		const stored = { common: { A: 1 }, encoders: {} };
		expect(clearsSettings(draft({ tool: 'none', settings: stored }))).toBe(true);
		expect(clearsSettings(draft({ encoder: 'vaapi_h264', settings: stored }))).toBe(true);
		expect(clearsSettings(draft({ tool: 'none' }))).toBe(false);
		expect(clearsSettings(draft({ encoder: 'any_h264', settings: stored }))).toBe(false);
	});
});
