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
	'on-tag-video'
];
const OTHER = [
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
		expect(theme).toContain('--color-on-status: var(--color-on-primary);');
		expect(theme).toContain('--color-on-tone: var(--color-on-primary);');
		expect(theme).toContain('--color-tag-movie: var(--color-info-soft);');
		expect(theme).toContain('--color-on-tag-movie: var(--color-on-info-soft);');
		expect(theme).toContain('--color-tag-tv: color-mix(in srgb, var(--color-accent-3) 30%, transparent);');
		expect(theme).toContain('--color-on-tag-tv: var(--color-accent-3);');
		expect(theme).toContain('--color-tag-music: var(--color-success-soft);');
		expect(theme).toContain('--color-on-tag-music: var(--color-on-success-soft);');
		expect(theme).toContain('--color-tag-iso: var(--color-warning-soft);');
		expect(theme).toContain('--color-tag-video: color-mix(in srgb, var(--color-accent-4) 30%, transparent);');
		expect(theme).toContain('--color-on-tag-video: var(--color-accent-4);');
		expect(theme).toContain('--color-danger-text: var(--color-danger);');
		expect(theme).toContain('--color-warning-text: var(--color-warning);');
		expect(theme).toContain('--color-success-text: var(--color-success);');
		expect(theme).toContain('--color-info-text: var(--color-primary-text);');
		expect(theme).toContain('--color-on-tag-iso: var(--color-on-warning-soft);');
		expect(theme).toContain('--color-tag-data: var(--color-warning-soft);');
		expect(theme).toContain('--color-on-tag-data: var(--color-on-warning-soft);');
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
			'on-success-soft'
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
