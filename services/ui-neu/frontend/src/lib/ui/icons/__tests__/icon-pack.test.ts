import { describe, it, expect } from 'vitest';
import { drawingMarkup, pathMarkup, strokeAttributes, type DrawStyle } from '../icon-pack';

describe('pathMarkup', () => {
	it('wraps a path d string in a path element', () => {
		expect(pathMarkup('M5 13l4 4L19 7')).toBe('<path d="M5 13l4 4L19 7"/>');
	});
});

describe('strokeAttributes', () => {
	it('spells out the stroke of a stroking pack', () => {
		const style: DrawStyle = {
			viewBox: '0 0 24 24',
			fill: 'none',
			stroke: { width: 1.5, linecap: 'square', linejoin: 'miter' }
		};
		expect(strokeAttributes(style)).toEqual({
			stroke: 'currentColor',
			'stroke-width': 1.5,
			'stroke-linecap': 'square',
			'stroke-linejoin': 'miter'
		});
	});

	it('is empty for a filled pack', () => {
		expect(strokeAttributes({ viewBox: '0 -960 960 960', fill: 'currentColor' })).toEqual({});
	});
});

describe('drawingMarkup', () => {
	const drawing = { outline: '<path d="M1 1"/>', filled: '<path d="M2 2"/>' };

	it('is the outline by default', () => {
		expect(drawingMarkup(drawing, false)).toBe('<path d="M1 1"/>');
	});

	it('is the filled form when asked and drawn', () => {
		expect(drawingMarkup(drawing, true)).toBe('<path d="M2 2"/>');
	});

	it('is the outline when asked for a filled form the pack lacks', () => {
		expect(drawingMarkup({ outline: '<path d="M1 1"/>' }, true)).toBe('<path d="M1 1"/>');
	});
});
