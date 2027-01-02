import { describe, it, expect } from 'vitest';
import { composite, contrastRatio, luminance, mixSrgb, parseColor, resolveColor } from '../contrast';

describe('parseColor', () => {
	it.each([
		['#fff', { r: 255, g: 255, b: 255, a: 1 }],
		['#000f', { r: 0, g: 0, b: 0, a: 1 }],
		['#2563eb', { r: 37, g: 99, b: 235, a: 1 }],
		['#2563eb80', { r: 37, g: 99, b: 235, a: 128 / 255 }],
		['rgb(37, 99, 235)', { r: 37, g: 99, b: 235, a: 1 }],
		['rgba(37, 99, 235, 0.5)', { r: 37, g: 99, b: 235, a: 0.5 }],
		['rgb(57 255 20)', { r: 57, g: 255, b: 20, a: 1 }],
		['rgb(127 29 29 / 0.35)', { r: 127, g: 29, b: 29, a: 0.35 }],
		['rgb(0 0 0 / .5)', { r: 0, g: 0, b: 0, a: 0.5 }],
		['white', { r: 255, g: 255, b: 255, a: 1 }],
		['black', { r: 0, g: 0, b: 0, a: 1 }],
		['transparent', { r: 0, g: 0, b: 0, a: 0 }],
		['  #FFF  ', { r: 255, g: 255, b: 255, a: 1 }]
	])('parses %s', (text, expected) => {
		const c = parseColor(text);
		expect(c).not.toBeNull();
		expect(c!.r).toBeCloseTo(expected.r, 5);
		expect(c!.g).toBeCloseTo(expected.g, 5);
		expect(c!.b).toBeCloseTo(expected.b, 5);
		expect(c!.a).toBeCloseTo(expected.a, 5);
	});

	it.each(['0.5rem', 'var(--color-x)', 'hsl(0 0% 0%)', '#12', 'rgb(1, 2)', ''])('returns null for %s', (text) => {
		expect(parseColor(text)).toBeNull();
	});
});

describe('mixSrgb', () => {
	const red = { r: 255, g: 0, b: 0, a: 1 };
	const blue = { r: 0, g: 0, b: 255, a: 1 };
	it('mixes opaque colours by weight', () => {
		expect(mixSrgb(red, blue, 0.3, 0.7)).toEqual({ r: 76.5, g: 0, b: 178.5, a: 1 });
	});
	it('mixes with transparent into a translucent colour of the opaque one (premultiplied)', () => {
		const t = { r: 0, g: 0, b: 0, a: 0 };
		expect(mixSrgb(red, t, 0.3, 0.7)).toEqual({ r: 255, g: 0, b: 0, a: 0.3 });
	});
	it('two transparent colours stay transparent', () => {
		const t = { r: 0, g: 0, b: 0, a: 0 };
		expect(mixSrgb(t, t, 0.5, 0.5)).toEqual({ r: 0, g: 0, b: 0, a: 0 });
	});
});

describe('composite', () => {
	it('lays a translucent colour over an opaque one', () => {
		const over = composite({ r: 255, g: 0, b: 0, a: 0.5 }, { r: 0, g: 0, b: 255, a: 1 });
		expect(over).toEqual({ r: 127.5, g: 0, b: 127.5, a: 1 });
	});
	it('returns an opaque colour unchanged', () => {
		const c = { r: 1, g: 2, b: 3, a: 1 };
		expect(composite(c, { r: 9, g: 9, b: 9, a: 1 })).toEqual(c);
	});
});

describe('luminance and contrastRatio', () => {
	it('white is 1, black is 0', () => {
		expect(luminance({ r: 255, g: 255, b: 255, a: 1 })).toBeCloseTo(1, 6);
		expect(luminance({ r: 0, g: 0, b: 0, a: 1 })).toBeCloseTo(0, 6);
	});
	it('white on black is 21, in either order', () => {
		const w = { r: 255, g: 255, b: 255, a: 1 };
		const k = { r: 0, g: 0, b: 0, a: 1 };
		expect(contrastRatio(w, k)).toBeCloseTo(21, 2);
		expect(contrastRatio(k, w)).toBeCloseTo(21, 2);
	});
	it('white on blue-600 is 5.17 (the WCAG reference figure)', () => {
		expect(contrastRatio({ r: 255, g: 255, b: 255, a: 1 }, { r: 37, g: 99, b: 235, a: 1 })).toBeCloseTo(5.17, 2);
	});
	it('a translucent foreground is composited over the background first', () => {
		const half = { r: 255, g: 255, b: 255, a: 0.5 };
		const k = { r: 0, g: 0, b: 0, a: 1 };
		expect(contrastRatio(half, k)).toBeCloseTo(contrastRatio({ r: 127.5, g: 127.5, b: 127.5, a: 1 }, k), 6);
	});
});

describe('resolveColor', () => {
	const lookup = (name: string) =>
		({
			'--color-primary': 'rgb(37, 99, 235)',
			'--color-surface': 'white',
			'--color-text': 'var(--color-p-gray-900)',
			'--color-p-gray-900': 'rgb(17, 24, 39)',
			'--color-tint': 'color-mix(in srgb, var(--color-primary) 10%, transparent)',
			'--color-raised': 'color-mix(in srgb, var(--color-surface) 30%, white)',
			'--color-loop': 'var(--color-loop)',
			'--size': '0.5rem'
		})[name];

	it('returns a literal', () => {
		expect(resolveColor('rgb(1, 2, 3)', lookup)).toEqual({ r: 1, g: 2, b: 3, a: 1 });
	});
	it('follows var() chains', () => {
		expect(resolveColor('var(--color-text)', lookup)).toEqual({ r: 17, g: 24, b: 39, a: 1 });
	});
	it('evaluates color-mix with one percentage (the other is the remainder)', () => {
		expect(resolveColor('var(--color-tint)', lookup)).toEqual({ r: 37, g: 99, b: 235, a: 0.1 });
		const raised = resolveColor('var(--color-raised)', lookup)!;
		expect(raised).toEqual({ r: 255, g: 255, b: 255, a: 1 });
	});
	it('a weight on the second colour alone, or on neither, splits the remainder', () => {
		const red = { r: 255, g: 0, b: 0, a: 1 };
		const blue = { r: 0, g: 0, b: 255, a: 1 };
		expect(resolveColor('color-mix(in srgb, rgb(255, 0, 0), rgb(0, 0, 255) 30%)', lookup)).toEqual(
			mixSrgb(red, blue, 0.7, 0.3)
		);
		expect(resolveColor('color-mix(in srgb, rgb(255, 0, 0), rgb(0, 0, 255))', lookup)).toEqual(
			mixSrgb(red, blue, 0.5, 0.5)
		);
	});
	it('evaluates color-mix with two percentages', () => {
		expect(resolveColor('color-mix(in srgb, black 25%, white 75%)', lookup)).toEqual({
			r: 191.25,
			g: 191.25,
			b: 191.25,
			a: 1
		});
	});
	it('returns null for an unknown name, a non-colour value, a self-reference or an unsupported function', () => {
		expect(resolveColor('var(--color-missing)', lookup)).toBeNull();
		expect(resolveColor('var(--size)', lookup)).toBeNull();
		expect(resolveColor('var(--color-loop)', lookup)).toBeNull();
		expect(resolveColor('color-mix(in oklch, red, blue)', lookup)).toBeNull();
		expect(resolveColor('color-mix(in srgb, var(--color-missing) 10%, white)', lookup)).toBeNull();
	});
});
