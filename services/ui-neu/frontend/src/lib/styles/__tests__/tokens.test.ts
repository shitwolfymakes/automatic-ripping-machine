import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const css = readFileSync(resolve(__dirname, '../tokens.css'), 'utf8');

const COLOR_ROLES = [
	'page',
	'surface',
	'surface-raised',
	'border',
	'border-strong',
	'text',
	'text-secondary',
	'text-muted',
	'text-faint',
	'primary',
	'primary-hover',
	'on-primary',
	'primary-text',
	'primary-tint-1',
	'primary-tint-2',
	'primary-tint-3',
	'backdrop',
	'danger',
	'danger-soft',
	'on-danger-soft',
	'warning',
	'warning-soft',
	'on-warning-soft',
	'success',
	'success-soft',
	'on-success-soft',
	'info',
	'info-soft',
	'on-info-soft',
	'danger-text',
	'warning-text',
	'success-text',
	'info-text',
	'status-scanning',
	'status-ripping',
	'status-transcoding',
	'status-finishing',
	'status-waiting',
	'status-success',
	'status-error',
	'accent-1',
	'accent-2',
	'accent-3',
	'accent-4',
	'on-status',
	'on-tone',
	'tag-movie',
	'on-tag-movie',
	'tag-tv',
	'on-tag-tv',
	'tag-music',
	'on-tag-music',
	'tag-iso',
	'on-tag-iso',
	'tag-data',
	'on-tag-data',
	'tag-video',
	'on-tag-video',
	'on-danger',
	'on-warning',
	'on-success',
	'on-info',
	'on-status-deep',
	'border-field',
	'disabled-fill'
];
const OTHER = [
	'--shape-edge',
	'--disabled-band',
	'--radius',
	'--shadow-1',
	'--shadow-2',
	'--font-display',
	'--font-mono',
	'--motion-fast',
	'--motion-base',
	'--ease',
	'--control-h',
	'--control-h-sm'
];

describe('tokens.css', () => {
	it('derives the raised surface from the surface in light and dark, so a scheme that sets only --color-surface still themes it', () => {
		const theme = css.slice(css.indexOf('@theme'), css.indexOf('}', css.indexOf('@theme')));
		const dark = css.slice(css.indexOf('.dark {'));
		for (const block of [theme, dark]) {
			expect(block).toMatch(/--color-surface-raised: color-mix\(in srgb, var\(--color-surface\) \d+%, white\);/);
		}
	});
	it('defaults the new fill-text and tag roles to the roles they replace, so no other scheme changes', () => {
		const theme = css.slice(css.indexOf('@theme'), css.indexOf('}', css.indexOf('@theme')));
		expect(theme).toContain('--color-on-status-deep: var(--color-on-primary);');
		expect(theme).toContain('--color-on-tone: var(--color-on-primary);');
		expect(theme).toContain('--color-on-danger: var(--color-on-tone);');
		expect(theme).toContain('--color-on-info: var(--color-on-tone);');
		expect(theme).toContain('--color-tag-movie: var(--color-info-soft);');
		expect(theme).toContain('--color-on-tag-movie: var(--color-on-info-soft);');
		expect(theme).toContain('--color-tag-tv: color-mix(in srgb, var(--color-accent-3) 30%, transparent);');
		expect(theme).toContain('--color-tag-music: var(--color-success-soft);');
		expect(theme).toContain('--color-on-tag-music: var(--color-on-success-soft);');
		expect(theme).toContain('--color-tag-iso: var(--color-warning-soft);');
		expect(theme).toContain('--color-tag-video: color-mix(in srgb, var(--color-accent-4) 30%, transparent);');
		expect(theme).toContain('--color-info-text: var(--color-primary-text);');
		expect(theme).toContain('--color-on-tag-iso: var(--color-on-warning-soft);');
		expect(theme).toContain('--color-tag-data: var(--color-warning-soft);');
		expect(theme).toContain('--color-on-tag-data: var(--color-on-warning-soft);');
	});
	it('reads the contrast defaults: the text ladder, the tone and tag text shades, black on the bright fills', () => {
		const theme = css.slice(css.indexOf('@theme'), css.indexOf('}', css.indexOf('@theme')));
		const dark = css.slice(css.indexOf('.dark {'));
		expect(theme).toContain('--color-text-muted: var(--color-p-gray-600);');
		expect(theme).toContain('--color-text-faint: rgb(102, 109, 123);');
		expect(dark).toContain('--color-text-faint: rgb(138, 145, 158);');
		expect(theme).toContain('--color-danger-text: rgb(185, 28, 28);');
		expect(theme).toContain('--color-warning-text: rgb(146, 64, 14);');
		expect(theme).toContain('--color-success-text: rgb(22, 101, 52);');
		for (const tone of ['danger', 'warning', 'success'])
			expect(dark).toContain(`--color-${tone}-text: var(--color-${tone});`);
		expect(theme).toContain('--color-on-warning: rgb(0, 0, 0);');
		expect(theme).toContain('--color-on-success: rgb(0, 0, 0);');
		expect(dark).toContain('--color-on-danger: rgb(0, 0, 0);');
		expect(theme).toContain('--color-on-status: rgb(0, 0, 0);');
		expect(theme).toContain('--color-on-tag-tv: rgb(91, 33, 182);');
		expect(dark).toContain('--color-on-tag-tv: rgb(196, 181, 253);');
		expect(theme).toContain('--color-on-tag-video: rgb(21, 94, 117);');
		expect(dark).toContain('--color-on-tag-video: rgb(34, 211, 238);');
		expect(theme).toContain(
			'--color-border-field: color-mix(in srgb, var(--color-primary) 78%, var(--color-surface-raised));'
		);
		expect(dark).toContain(
			'--color-border-field: color-mix(in srgb, var(--color-primary-text) 63%, var(--color-surface-raised));'
		);
		expect(theme).toContain(
			'--color-disabled-fill: color-mix(in srgb, var(--color-text) 5%, var(--color-surface-raised));'
		);
		expect(css).toContain('--shape-edge: 0 0 0 1px color-mix(in srgb, var(--color-text) 50%, transparent);');
		expect(dark).toContain('--shape-edge: none;');
		expect(css).toMatch(/--disabled-band: repeating-linear-gradient\(\s*135deg,/);
	});
	it('declares every colour role in @theme', () => {
		const theme = css.slice(css.indexOf('@theme'), css.indexOf('}', css.indexOf('@theme')));
		for (const role of COLOR_ROLES) expect(theme, role).toMatch(new RegExp(`--color-${role}:`));
	});
	it('declares the non-colour tokens', () => {
		for (const t of OTHER) expect(css).toContain(`${t}:`);
	});
	it('flips every semantic role under .dark', () => {
		const dark = css.slice(css.indexOf('.dark {'));
		for (const role of [
			'page',
			'surface',
			'surface-raised',
			'border',
			'border-strong',
			'text',
			'text-secondary',
			'text-muted',
			'text-faint',
			'primary-text',
			'backdrop',
			'danger',
			'danger-soft',
			'on-danger-soft',
			'warning',
			'warning-soft',
			'on-warning-soft',
			'success',
			'success-soft',
			'on-success-soft',
			'danger-text',
			'warning-text',
			'success-text',
			'on-danger',
			'on-tag-tv',
			'on-tag-video',
			'border-field'
		]) {
			expect(dark, role).toMatch(new RegExp(`--color-${role}:`));
		}
	});
	it('defines the class-driven dark variant', () => {
		expect(css).toContain('@variant dark (&:where(.dark, .dark *));');
	});
	it('carries none of the removed legacy aliases', () => {
		for (const alias of [
			'--color-primary-dark:',
			'--color-primary-light-bg:',
			'--color-primary-light-bg-dark:',
			'--color-primary-text-dark:',
			'--color-primary-border:',
			'--color-page-dark:',
			'--color-surface-dark:'
		]) {
			expect(css, alias).not.toContain(alias);
		}
	});
});
