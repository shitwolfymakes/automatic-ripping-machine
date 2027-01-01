import { describe, it, expect } from 'vitest';
import { allOnPreset, extrasRoles, matchingPreset, presetSet, switchVariant } from '../extras-presets';
import { EXTRAS_PRESETS } from './extras-fixture';

const withPreset = EXTRAS_PRESETS.transcode;
const ripOnly = EXTRAS_PRESETS.rip_only;

describe('extras presets', () => {
	it('picks the set that fits the transcode step', () => {
		expect(presetSet(EXTRAS_PRESETS, true)).toBe(withPreset);
		expect(presetSet(EXTRAS_PRESETS, false)).toBe(ripOnly);
	});

	it('lists the roles in the presets order', () => {
		expect(extrasRoles(withPreset)[0]).toBe('trailer');
		expect(extrasRoles(withPreset)).toHaveLength(7);
	});

	it('names the preset a template is exactly, else null', () => {
		expect(matchingPreset('trailer', withPreset.folders.trailer, withPreset)).toBe('folders');
		expect(matchingPreset('trailer', withPreset.suffix.trailer, withPreset)).toBe('suffix');
		expect(matchingPreset('trailer', '{title}/mine', withPreset)).toBeNull();
	});

	it('puts every role on one preset, as a copy', () => {
		const all = allOnPreset(withPreset, 'suffix');
		expect(all).toEqual(withPreset.suffix);
		expect(all).not.toBe(withPreset.suffix);
	});

	it('moves preset templates to the other variant and keeps a custom one', () => {
		const templates = { ...withPreset.folders, short: withPreset.suffix.short, trailer: '{title}/mine - {ext}' };
		expect(switchVariant(templates, EXTRAS_PRESETS, true, false)).toEqual({
			...ripOnly.folders,
			short: ripOnly.suffix.short,
			trailer: '{title}/mine - {ext}'
		});
	});

	it('returns the templates untouched when the variant does not change', () => {
		const templates = allOnPreset(withPreset, 'folders');
		expect(switchVariant(templates, EXTRAS_PRESETS, true, true)).toBe(templates);
	});
});
