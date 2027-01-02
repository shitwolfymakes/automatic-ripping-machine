import { describe, it, expect, beforeEach } from 'vitest';
import { get } from 'svelte/store';
import { colorScheme, schemeLocksMode } from '../color-scheme';
import { applySchemeToDocument } from '$lib/themes/apply-scheme';
import { COLOR_SCHEMES } from '$lib/themes/builtin-schemes';

describe('schemeLocksMode', () => {
	it('returns true for a scheme with mode set', () => {
		colorScheme.set('glass');
		expect(get(schemeLocksMode)).toBe(true);
	});

	it('returns false for a scheme without mode', () => {
		colorScheme.set('blue');
		expect(get(schemeLocksMode)).toBe(false);
	});

	it('returns false for an unknown scheme id', () => {
		colorScheme.set('nonexistent');
		expect(get(schemeLocksMode)).toBe(false);
	});
});

describe('applyScheme effective-mode tokens', () => {
	const DEFAULT_SCHEME = COLOR_SCHEMES[0]; // 'blue' / Default

	// colorScheme is a plain writable store: setting it to the value it
	// already holds does not notify subscribers, so applyScheme would not
	// re-run. Force a re-apply the same way the app does when the mode
	// changes: bounce through a different id first.
	function reapply(id: string) {
		colorScheme.set(id === 'blue' ? 'sunset' : 'blue');
		colorScheme.set(id);
	}

	beforeEach(() => {
		document.documentElement.classList.remove('dark');
		document.documentElement.removeAttribute('style');
		localStorage.clear();
	});

	it('writes the dark twin of a token when the saved theme is dark', () => {
		localStorage.setItem('theme', 'dark');
		reapply(DEFAULT_SCHEME.id);
		const surface = document.documentElement.style.getPropertyValue('--color-surface').trim();
		expect(surface).toBe(DEFAULT_SCHEME.tokens['--color-surface-dark']);
	});

	it('writes the light value once the saved theme switches back to light and the scheme re-applies', () => {
		localStorage.setItem('theme', 'dark');
		reapply(DEFAULT_SCHEME.id);
		expect(document.documentElement.style.getPropertyValue('--color-surface').trim()).toBe(
			DEFAULT_SCHEME.tokens['--color-surface-dark']
		);

		localStorage.setItem('theme', 'light');
		reapply(DEFAULT_SCHEME.id);
		expect(document.documentElement.style.getPropertyValue('--color-surface').trim()).toBe(
			DEFAULT_SCHEME.tokens['--color-surface']
		);
	});

	it('flips --color-page and --color-primary-text along with --color-surface', () => {
		localStorage.setItem('theme', 'dark');
		reapply(DEFAULT_SCHEME.id);
		expect(document.documentElement.style.getPropertyValue('--color-page').trim()).toBe(
			DEFAULT_SCHEME.tokens['--color-page-dark']
		);
		expect(document.documentElement.style.getPropertyValue('--color-primary-text').trim()).toBe(
			DEFAULT_SCHEME.tokens['--color-primary-text-dark']
		);
	});

	it('reads the -dark twins as data and does not write them onto <html>', () => {
		localStorage.setItem('theme', 'dark');
		reapply(DEFAULT_SCHEME.id);
		expect(document.documentElement.style.getPropertyValue('--color-surface-dark')).toBe('');
		expect(document.documentElement.style.getPropertyValue('--color-page-dark')).toBe('');
	});

	it('keeps --color-primary mode-invariant even when a scheme carries a --color-primary-dark token', () => {
		localStorage.setItem('theme', 'dark');
		const scheme = {
			...DEFAULT_SCHEME,
			tokens: { ...DEFAULT_SCHEME.tokens, '--color-primary-dark': 'rgb(1, 2, 3)' }
		};
		applySchemeToDocument(scheme, '');
		expect(document.documentElement.style.getPropertyValue('--color-primary').trim()).toBe(
			DEFAULT_SCHEME.tokens['--color-primary']
		);
		expect(document.documentElement.style.getPropertyValue('--color-primary-dark')).toBe('');
	});

	it('Okabe-Ito writes bright tone fills with black text in both modes, and tone text that darkens in light', () => {
		localStorage.setItem('theme', 'dark');
		reapply('okabe-ito');
		const style = document.documentElement.style;
		expect(style.getPropertyValue('--color-on-tone').trim()).toBe('rgb(0, 0, 0)');
		expect(style.getPropertyValue('--color-on-danger-soft').trim()).toBe('rgb(255, 113, 0)');
		expect(style.getPropertyValue('--color-success').trim()).toBe('rgb(0, 205, 149)');
		expect(style.getPropertyValue('--color-success-text').trim()).toBe('rgb(0, 205, 149)');
		localStorage.setItem('theme', 'light');
		reapply('okabe-ito');
		expect(style.getPropertyValue('--color-on-tone').trim()).toBe('rgb(0, 0, 0)');
		expect(style.getPropertyValue('--color-success').trim()).toBe('rgb(0, 205, 149)');
		expect(style.getPropertyValue('--color-success-text').trim()).toBe('rgb(0, 122, 89)');
	});

	it('leaving Okabe-Ito clears its tokens from <html>', () => {
		reapply('okabe-ito');
		expect(document.documentElement.style.getPropertyValue('--color-on-status')).not.toBe('');
		reapply(DEFAULT_SCHEME.id);
		expect(document.documentElement.style.getPropertyValue('--color-on-status')).toBe('');
		expect(document.documentElement.style.getPropertyValue('--color-tag-movie')).toBe('');
	});

	it('does not write a -dark value for a role the scheme does not pair (e.g. --radius)', () => {
		localStorage.setItem('theme', 'dark');
		reapply(DEFAULT_SCHEME.id);
		expect(document.documentElement.style.getPropertyValue('--radius').trim()).toBe(DEFAULT_SCHEME.tokens['--radius']);
	});

	it('restores a saved light preference after leaving a mode-locked scheme, instead of inheriting its leftover dark class', () => {
		localStorage.setItem('theme', 'light');

		// A mode-locked scheme (lcars, mode: 'dark') forces the dark class on,
		// independent of the saved preference.
		reapply('lcars');
		expect(document.documentElement.classList.contains('dark')).toBe(true);

		// Switching to an unlocked scheme must recompute the mode from the
		// saved preference, not from the dark class lcars left behind.
		reapply('blue');
		expect(document.documentElement.classList.contains('dark')).toBe(false);
		expect(document.documentElement.style.getPropertyValue('--color-surface').trim()).toBe(
			DEFAULT_SCHEME.tokens['--color-surface']
		);
	});
});

describe('theme store toggling re-applies scheme tokens', () => {
	const DEFAULT_SCHEME = COLOR_SCHEMES[0]; // 'blue' / Default

	beforeEach(() => {
		document.documentElement.classList.remove('dark');
		document.documentElement.removeAttribute('style');
		localStorage.clear();
		colorScheme.set(DEFAULT_SCHEME.id);
	});

	it('toggleTheme flips --color-surface to the dark value with no colorScheme change', async () => {
		const { theme, toggleTheme } = await import('../theme');
		theme.set('dark');
		theme.set('light'); // force a change notification regardless of prior test state
		expect(document.documentElement.style.getPropertyValue('--color-surface').trim()).toBe(
			DEFAULT_SCHEME.tokens['--color-surface']
		);

		toggleTheme();
		expect(get(theme)).toBe('dark');
		expect(document.documentElement.classList.contains('dark')).toBe(true);
		expect(document.documentElement.style.getPropertyValue('--color-surface').trim()).toBe(
			DEFAULT_SCHEME.tokens['--color-surface-dark']
		);
	});

	it('toggleTheme back to light flips --color-surface back to the light value', async () => {
		const { theme, toggleTheme } = await import('../theme');
		theme.set('light');
		theme.set('dark'); // force a change notification regardless of prior test state
		expect(document.documentElement.style.getPropertyValue('--color-surface').trim()).toBe(
			DEFAULT_SCHEME.tokens['--color-surface-dark']
		);

		toggleTheme();
		expect(get(theme)).toBe('light');
		expect(document.documentElement.classList.contains('dark')).toBe(false);
		expect(document.documentElement.style.getPropertyValue('--color-surface').trim()).toBe(
			DEFAULT_SCHEME.tokens['--color-surface']
		);
	});

	it('does not re-apply when the active scheme locks the mode', async () => {
		colorScheme.set('lcars'); // mode: 'dark'
		const lcars = COLOR_SCHEMES.find((s) => s.id === 'lcars')!;
		const { theme, toggleTheme } = await import('../theme');
		theme.set('dark');
		expect(document.documentElement.style.getPropertyValue('--color-surface').trim()).toBe(
			lcars.tokens['--color-surface']
		);

		// Toggling the theme store while a locked scheme is active must not
		// change the locked scheme's own tokens.
		toggleTheme();
		expect(document.documentElement.style.getPropertyValue('--color-surface').trim()).toBe(
			lcars.tokens['--color-surface']
		);
	});
});
