import { describe, it, expect } from 'vitest';
import { ICON_NAMES } from '../icon-names';
import materialNames from '../material-names.json';

describe('ICON_NAMES', () => {
	it('lists the 76 default-pack names and the 12 of our own', () => {
		expect(ICON_NAMES).toHaveLength(90);
	});

	it('is sorted with no duplicates', () => {
		expect([...ICON_NAMES]).toEqual([...new Set(ICON_NAMES)].sort());
	});

	it('is kebab-case throughout', () => {
		for (const name of ICON_NAMES) expect(name).toMatch(/^[a-z0-9]+(-[a-z0-9]+)*$/);
	});

	it('names the disc after its meaning, not after Lucide', () => {
		expect(ICON_NAMES).toContain('disc');
		expect(ICON_NAMES).not.toContain('disc-3');
	});

	it('is mapped to a Material symbol name for name', () => {
		expect(Object.keys(materialNames).sort()).toEqual([...ICON_NAMES]);
	});
});
