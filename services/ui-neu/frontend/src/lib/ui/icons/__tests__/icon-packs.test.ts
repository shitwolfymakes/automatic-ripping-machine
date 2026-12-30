import { describe, it, expect } from 'vitest';
import { ICON_PACKS, lookupIconPack, lookupIn } from '../icon-packs';
import { TEST_PACK } from '../__fixtures__/test-pack';

describe('lookupIn', () => {
	const packs = { test: TEST_PACK };

	it('gives the pack registered under the id', () => {
		expect(lookupIn(packs, 'test')).toBe(TEST_PACK);
	});

	it('gives undefined for no id', () => {
		expect(lookupIn(packs, undefined)).toBeUndefined();
	});

	it('gives undefined for an id no pack is registered under', () => {
		expect(lookupIn(packs, 'nope')).toBeUndefined();
	});

	it.each(['constructor', '__proto__', 'toString', 'hasOwnProperty'])(
		'gives undefined for the prototype member "%s", which a user theme could name',
		(id) => {
			expect(lookupIn(packs, id)).toBeUndefined();
		}
	);
});

describe('lookupIconPack', () => {
	it('reads the app registry, which holds no pack today', () => {
		expect(ICON_PACKS).toEqual({});
		expect(lookupIconPack(undefined)).toBeUndefined();
		expect(lookupIconPack('nope')).toBeUndefined();
		expect(lookupIconPack('constructor')).toBeUndefined();
	});
});
