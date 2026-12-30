import { describe, it, expect } from 'vitest';
import { MARK_GLYPH, markForTone, markResult } from '../status-mark';

describe('MARK_GLYPH', () => {
	it('names the mark drawn on each result dot', () => {
		expect(MARK_GLYPH).toEqual({ pass: 'check', fail: 'x', caution: 'alert-mark' });
	});
});

describe('markResult', () => {
	it('reads a passing check as pass and a failing one as fail', () => {
		expect(markResult(true)).toBe('pass');
		expect(markResult(false)).toBe('fail');
	});
});

describe('markForTone', () => {
	it.each([
		['ok', 'pass'],
		['warning', 'caution'],
		['danger', 'fail'],
		['busy', 'busy']
	] as const)('maps the %s strip to a %s mark', (tone, result) => {
		expect(markForTone(tone)).toBe(result);
	});

	it('has no mark for a muted strip', () => {
		expect(markForTone('muted')).toBeNull();
	});
});
