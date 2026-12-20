import { describe, it, expect } from 'vitest';
import type { HandbrakeSchemaSlimView } from '$lib/types/api.gen';
import { BASE_MISMATCH, MISSING_BASE, baseErrors, missingBaseErrors, unfitBases } from '../base-match';
import { initialDraft, type Draft } from '../draft';
import fixture from './fixtures/slim-schema.json';

const schema = fixture as unknown as HandbrakeSchemaSlimView;
const draft = (over: Partial<Draft>): Draft => ({ ...initialDraft(null), ...over });

describe('baseErrors', () => {
	// The same pairs the backend's router tests refuse and accept.
	it.each([
		['any_h264', 'H.265 MKV 1080p30'],
		['any_h265', 'H.264 MKV 1080p30'],
		['cpu_h265', 'H.264 MKV 1080p30'],
		['nvenc_h265', 'H.265 MKV 720p30']
	])('marks %s on %s', (encoder, preset_ref) => {
		expect(baseErrors('ref', draft({ encoder, preset_ref }), schema)).toEqual({ ref: BASE_MISMATCH });
	});

	it.each([
		['nvenc_h265', 'H.265 MKV 1080p30'],
		['any_h265', 'H.265 MKV 720p30'],
		['any_h265', 'H.265 NVENC 1080p'],
		['preset', 'H.264 MKV 1080p30'],
		['vaapi_h264', 'H.265 MKV 1080p30'],
		['cpu_h265', null],
		['cpu_h265', 'No Such Preset']
	])('accepts %s on %s', (encoder, preset_ref) => {
		expect(baseErrors('ref', draft({ encoder, preset_ref }), schema)).toEqual({});
	});

	it('counts a stored base of the encoder family', () => {
		const family_bases = { nvenc_h265: 'H.265 NVENC 1080p' };
		const d = draft({ encoder: 'nvenc_h265', preset_ref: 'H.265 MKV 720p30', family_bases });
		expect(baseErrors('ref', d, schema)).toEqual({});
		expect(unfitBases(d, schema)).not.toContain('H.265 MKV 720p30');
		expect(unfitBases(d, schema)).toContain('H.265 MKV 480p30');
	});

	it('checks nothing without a schema or for another tool', () => {
		const d = draft({ encoder: 'cpu_h265', preset_ref: 'H.264 MKV 1080p30' });
		expect(baseErrors('ref', d, null)).toEqual({});
		expect(baseErrors('ref', { ...d, tool: 'none' }, schema)).toEqual({});
	});
});

describe('unfitBases', () => {
	it('lists the presets of other codecs, and none without a schema', () => {
		const unfit = unfitBases(draft({ encoder: 'cpu_h265' }), schema);
		expect(unfit).toContain('H.264 MKV 1080p30');
		expect(unfit).not.toContain('H.265 MKV 1080p30');
		expect(unfitBases(draft({ encoder: 'cpu_h265' }), null)).toEqual([]);
	});
});

describe('missingBaseErrors', () => {
	const settings = { common: { PictureCropMode: 0 }, encoders: {} };

	it('marks a HandBrake draft with neither a base preset nor a setting', () => {
		expect(missingBaseErrors('ref', draft({}))).toEqual({ ref: MISSING_BASE });
	});

	it.each<[string, Partial<Draft>]>([
		['a base preset', { preset_ref: 'H.265 MKV 1080p30' }],
		['a setting', { settings }],
		['an ffmpeg encoder', { encoder: 'vaapi_h265' }],
		['another tool', { tool: 'none' }]
	])('accepts %s', (_name, over) => {
		expect(missingBaseErrors('ref', draft(over))).toEqual({});
	});
});
