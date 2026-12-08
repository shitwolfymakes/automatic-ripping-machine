import { describe, it, expect } from 'vitest';
import { allOnPreset, extrasRoles, hasExtras, matchingPreset, presetSet, switchVariant } from '../extras-presets';
import { EXTRAS_PRESETS } from './extras-fixture';

const withPreset = EXTRAS_PRESETS.movie.transcode;
const ripOnly = EXTRAS_PRESETS.movie.rip_only;

describe('extras presets', () => {
	it('picks the set that fits the transcode step', () => {
		expect(presetSet(EXTRAS_PRESETS, 'movie', true)).toBe(withPreset);
		expect(presetSet(EXTRAS_PRESETS, 'movie', false)).toBe(ripOnly);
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
		expect(switchVariant(templates, EXTRAS_PRESETS, 'movie', true, false)).toEqual({
			...ripOnly.folders,
			short: ripOnly.suffix.short,
			trailer: '{title}/mine - {ext}'
		});
	});

	it('returns the templates untouched when the variant does not change', () => {
		const templates = allOnPreset(withPreset, 'folders');
		expect(switchVariant(templates, EXTRAS_PRESETS, 'movie', true, true)).toBe(templates);
	});

	it('serves a show its own presets under the show folder', () => {
		const tv = presetSet(EXTRAS_PRESETS, 'tv', true);
		expect(tv).toBe(EXTRAS_PRESETS.tv.transcode);
		expect(tv.folders.featurette).toBe('{show} ({year?})/Featurettes/{extra_title} - {transcode_slug}.{ext}');
		expect(presetSet(EXTRAS_PRESETS, 'tv', false)).toBe(EXTRAS_PRESETS.tv.rip_only);
		const moved = switchVariant({ ...tv.folders }, EXTRAS_PRESETS, 'tv', true, false);
		expect(moved).toEqual(EXTRAS_PRESETS.tv.rip_only.folders);
	});

	it('knows which media types carry extras', () => {
		expect(['movie', 'tv', 'music', 'data', 'iso'].filter(hasExtras)).toEqual(['movie', 'tv']);
	});
});
