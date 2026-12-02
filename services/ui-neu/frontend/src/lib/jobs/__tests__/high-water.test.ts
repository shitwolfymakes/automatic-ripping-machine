import { describe, it, expect } from 'vitest';
import { shownPct } from '../high-water';

describe('shownPct', () => {
	it('keeps the high value for a lower percent in the same attempt', () => {
		expect(shownPct({ attempts: 1, pct: 70 }, 1, 60)).toEqual({ attempts: 1, pct: 70 });
	});

	it('rises with a higher percent', () => {
		expect(shownPct({ attempts: 1, pct: 70 }, 1, 72)).toEqual({ attempts: 1, pct: 72 });
	});

	it('drops when the attempt changes', () => {
		expect(shownPct({ attempts: 1, pct: 70 }, 2, 5)).toEqual({ attempts: 2, pct: 5 });
	});

	it('keeps the stored percent when the new one is unknown, and is null with nothing stored', () => {
		expect(shownPct({ attempts: 1, pct: 70 }, 1, null)).toEqual({ attempts: 1, pct: 70 });
		expect(shownPct({ attempts: 1, pct: null }, 1, 5)).toEqual({ attempts: 1, pct: 5 });
		expect(shownPct(undefined, 1, null)).toEqual({ attempts: 1, pct: null });
	});
});
