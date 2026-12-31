import { describe, it, expect } from 'vitest';
import type { ColorScheme } from '../builtin-schemes';
import { effectiveTokens, modesOf, parseTokensCss } from '../effective-tokens';

const css = `/* header */
@theme {
	--color-p-gray-900: rgb(17, 24, 39);
	/* a comment with a colon: here */
	--color-text: var(--color-p-gray-900);
	--color-surface-raised: color-mix(in srgb, var(--color-surface) 30%, white);
	--radius-sm: calc(var(--radius) * 0.25);
}

:root {
	--radius: 0.5rem;
	--shape-edge: 0 0 0 1px black;
}

@variant dark (&:where(.dark, .dark *));

.dark {
	--color-text: rgb(243, 244, 246);
	--shape-edge: none;
}

@keyframes x { 0% { opacity: 0; } }
`;

describe('parseTokensCss', () => {
	const base = parseTokensCss(css);
	it('a sheet without a .dark block has no dark values, and an unclosed block runs to the end', () => {
		const partial = parseTokensCss('@theme {\n\t--color-a: red;\n\t@supports (x) { color: blue; }\n\t--color-b: blue;');
		expect([...partial.light.entries()]).toEqual([
			['--color-a', 'red'],
			['--color-b', 'blue']
		]);
		expect(partial.dark.size).toBe(0);
	});
	it('reads the @theme and :root declarations as the light values', () => {
		expect(base.light.get('--color-text')).toBe('var(--color-p-gray-900)');
		expect(base.light.get('--color-surface-raised')).toBe('color-mix(in srgb, var(--color-surface) 30%, white)');
		expect(base.light.get('--radius')).toBe('0.5rem');
		expect(base.light.get('--shape-edge')).toBe('0 0 0 1px black');
	});
	it('reads the .dark block as the dark values and nothing else', () => {
		expect(base.dark.get('--color-text')).toBe('rgb(243, 244, 246)');
		expect(base.dark.get('--shape-edge')).toBe('none');
		expect(base.dark.has('--radius')).toBe(false);
		expect([...base.dark.keys()]).toEqual(['--color-text', '--shape-edge']);
	});
});

const base = {
	light: new Map([
		['--color-page', 'rgb(1, 1, 1)'],
		['--color-primary', 'rgb(2, 2, 2)'],
		['--color-text', 'rgb(3, 3, 3)']
	]),
	dark: new Map([
		['--color-page', 'rgb(11, 11, 11)'],
		['--color-text', 'rgb(13, 13, 13)']
	])
};

function scheme(tokens: Record<string, string>, mode?: 'light' | 'dark'): ColorScheme {
	return { id: 't', label: 't', swatch: '#000', tokens, mode };
}

describe('effectiveTokens', () => {
	it('light: the scheme base value wins over tokens.css', () => {
		const t = effectiveTokens(
			scheme({ '--color-page': 'rgb(9, 9, 9)', '--color-page-dark': 'rgb(8, 8, 8)' }),
			'light',
			base
		);
		expect(t('--color-page')).toBe('rgb(9, 9, 9)');
		expect(t('--color-text')).toBe('rgb(3, 3, 3)');
	});
	it('dark: the -dark twin, else the scheme base value (as applyTokens writes it), else tokens.css dark, else light', () => {
		const t = effectiveTokens(
			scheme({ '--color-page': 'rgb(9, 9, 9)', '--color-page-dark': 'rgb(8, 8, 8)', '--color-text': 'rgb(7, 7, 7)' }),
			'dark',
			base
		);
		expect(t('--color-page')).toBe('rgb(8, 8, 8)');
		expect(t('--color-text')).toBe('rgb(7, 7, 7)');
		expect(t('--color-primary')).toBe('rgb(2, 2, 2)');
		expect(effectiveTokens(scheme({}), 'dark', base)('--color-page')).toBe('rgb(11, 11, 11)');
	});
	it('never reads --color-primary-dark as the dark twin of the mode-invariant primary', () => {
		const t = effectiveTokens(
			scheme({ '--color-primary': 'rgb(5, 5, 5)', '--color-primary-dark': 'rgb(4, 4, 4)' }),
			'dark',
			base
		);
		expect(t('--color-primary')).toBe('rgb(5, 5, 5)');
	});
	it('returns undefined for a name nobody declares', () => {
		expect(effectiveTokens(scheme({}), 'light', base)('--color-nope')).toBeUndefined();
	});
});

describe('modesOf', () => {
	it('is both modes for a free scheme and the locked one otherwise', () => {
		expect(modesOf(scheme({}))).toEqual(['light', 'dark']);
		expect(modesOf(scheme({}, 'dark'))).toEqual(['dark']);
		expect(modesOf(scheme({}, 'light'))).toEqual(['light']);
	});
});
