import { describe, it, expect } from 'vitest';
import { ICON_NAMES } from '../icon-names';
import { pathMarkup } from '../icon-pack';
import { MATERIAL_PACK } from '../material-pack';
import { MATERIAL_PATHS } from '../material-paths.gen';

describe('MATERIAL_PACK', () => {
	it('fills shapes on the Material 960 grid', () => {
		expect(MATERIAL_PACK.style).toEqual({ viewBox: '0 -960 960 960', fill: 'currentColor' });
	});

	it('draws every name', () => {
		expect(Object.keys(MATERIAL_PACK.icons).sort()).toEqual([...ICON_NAMES]);
	});

	it('wraps the generated path data as path elements', () => {
		expect(MATERIAL_PACK.icons.check.outline).toBe(pathMarkup(MATERIAL_PATHS.check.outline));
		expect(MATERIAL_PACK.icons.check.filled).toBeUndefined();
		expect(MATERIAL_PACK.icons.warning.filled).toBe(pathMarkup(MATERIAL_PATHS.warning.filled ?? ''));
	});
});
