import { describe, it, expect } from 'vitest';
import { get } from 'svelte/store';
import { schemeIconPack } from '../icon-pack';

describe('schemeIconPack', () => {
	it('starts with no scheme pack', () => {
		expect(get(schemeIconPack)).toBeUndefined();
	});
});
