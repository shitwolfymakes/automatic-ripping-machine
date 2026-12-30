import { describe, it, expect } from 'vitest';
import { LEGACY_PACK } from '../legacy-pack';
import { GLYPH_PATHS } from '../../glyph-names';

describe('LEGACY_PACK', () => {
	it('strokes 2px round on a 24 grid', () => {
		expect(LEGACY_PACK.style).toEqual({
			viewBox: '0 0 24 24',
			fill: 'none',
			stroke: { width: 2, linecap: 'round', linejoin: 'round' }
		});
	});

	it('draws exactly the glyph names', () => {
		expect(Object.keys(LEGACY_PACK.icons)).toEqual(Object.keys(GLYPH_PATHS));
	});

	it('has an outline and no filled form per name', () => {
		expect(LEGACY_PACK.icons.check?.outline).toBe('<path d="M5 13l4 4L19 7"/>');
		expect(LEGACY_PACK.icons.check?.filled).toBeUndefined();
	});
});
