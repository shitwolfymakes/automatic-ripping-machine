import { describe, it, expect } from 'vitest';
import { ICON_PACKS, lookupIconPack } from '../icon-packs';

describe('lookupIconPack', () => {
	it('gives undefined for no id', () => {
		expect(lookupIconPack(undefined)).toBeUndefined();
	});

	it('gives undefined for an id no pack is registered under', () => {
		expect(lookupIconPack('nope')).toBeUndefined();
	});

	it('gives the registered pack for its id', () => {
		for (const [id, pack] of Object.entries(ICON_PACKS)) {
			expect(lookupIconPack(id)).toBe(pack);
		}
	});
});
