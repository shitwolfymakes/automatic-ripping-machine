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
	'disabled-fill',
	'status-scanning-text',
	'status-ripping-text',
	'status-transcoding-text',
	'status-finishing-text',
	'status-waiting-text',
	'status-success-text',
	'status-error-text',
	'on-status-scanning',
	'on-status-ripping',
	'on-status-transcoding',
	'on-status-finishing',
	'on-status-waiting',
	'on-status-success',
	'on-status-error',
	'accent-3-text',
	'accent-4-text',
	'toggle-off',
	'btn-fill',
	'btn-fill-hover',
	'btn-label',
	'btn-ghost-fill',
	'btn-ghost-fill-hover',
	'btn-pressed-fill',
	'btn-pressed-label',
	'btn-warning-fill',
	'btn-danger-fill',
	'btn-success',
	'btn-success-hover',
	'on-btn-success'
];
const OTHER = [
	'--shape-edge',
	'--badge-status-tint',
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
		expect(theme).toContain(
			'--color-border-field: color-mix(in srgb, var(--color-primary) 78%, var(--color-surface-raised));'
		);
		expect(dark).toContain(
			'--color-border-field: color-mix(in srgb, var(--color-primary-text) 63%, var(--color-surface-raised));'
		);
		expect(theme).toContain(
			'--color-disabled-fill: color-mix(in srgb, var(--color-text) 5%, var(--color-surface-raised));'
		);
		expect(css).toContain('--shape-edge: color-mix(in srgb, var(--color-text) 50%, transparent);');
		expect(dark).toContain('--shape-edge: transparent;');
		expect(css).toMatch(/--disabled-band: repeating-linear-gradient\(\s*135deg,/);
	});
	it('reads the Default fixes: pill text per status, text per solid status fill, accent text, the toggle track', () => {
		const theme = css.slice(css.indexOf('@theme'), css.indexOf('}', css.indexOf('@theme')));
		const dark = css.slice(css.indexOf('.dark {'));
		const pillText: [string, string, string][] = [
			['scanning', 'rgb(21, 94, 117)', 'rgb(103, 232, 249)'],
			['ripping', 'rgb(29, 78, 216)', 'rgb(147, 197, 253)'],
			['transcoding', 'rgb(109, 40, 217)', 'rgb(196, 181, 253)'],
			['finishing', 'rgb(146, 64, 14)', 'rgb(252, 211, 77)'],
			['waiting', 'rgb(133, 77, 14)', 'rgb(253, 224, 71)'],
			['success', 'rgb(22, 101, 52)', 'rgb(134, 239, 172)'],
			['error', 'rgb(185, 28, 28)', 'rgb(252, 165, 165)']
		];
		for (const [status, light, darkShade] of pillText) {
			expect(theme).toContain(`--color-status-${status}-text: ${light};`);
			expect(dark).toContain(`--color-status-${status}-text: ${darkShade};`);
		}
		for (const status of ['scanning', 'finishing', 'waiting', 'success'])
			expect(theme).toContain(`--color-on-status-${status}: rgb(17, 24, 39);`);
		for (const status of ['ripping', 'transcoding', 'error'])
			expect(theme).toContain(`--color-on-status-${status}: var(--color-on-status-deep);`);
		expect(theme).toContain('--color-status-waiting: rgb(250, 204, 21);');
		expect(dark).not.toContain('--color-status-waiting:');
		expect(theme).toContain('--color-accent-3-text: rgb(76, 29, 149);');
		expect(dark).toContain('--color-accent-3-text: rgb(221, 214, 254);');
		expect(theme).toContain('--color-accent-4-text: rgb(22, 78, 99);');
		expect(dark).toContain('--color-accent-4-text: rgb(207, 250, 254);');
		expect(theme).toContain('--color-on-tag-tv: var(--color-accent-3-text);');
		expect(theme).toContain('--color-on-tag-video: var(--color-accent-4-text);');
		expect(dark).not.toContain('--color-on-tag-tv:');
		expect(dark).not.toContain('--color-on-tag-video:');
		expect(theme).toContain('--color-toggle-off: rgb(107, 114, 128);');
		expect(dark).not.toContain('--color-toggle-off:');
		expect(css).toMatch(/:root \{[^}]*--badge-status-tint: 14%;/s);
		expect(dark).toContain('--badge-status-tint: 22%;');
	});
	it('reads the button fills and labels: soft primary, ghost, pressed, the tone tints and the success pair', () => {
		const theme = css.slice(css.indexOf('@theme'), css.indexOf('}', css.indexOf('@theme')));
		const dark = css.slice(css.indexOf('.dark {'));
		expect(theme).toContain('--color-btn-fill: color-mix(in srgb, var(--color-primary) 12%, transparent);');
		expect(dark).toContain('--color-btn-fill: color-mix(in srgb, var(--color-primary) 20%, transparent);');
		expect(theme).toContain('--color-btn-fill-hover: color-mix(in srgb, var(--color-primary) 20%, transparent);');
		expect(dark).toContain('--color-btn-fill-hover: color-mix(in srgb, var(--color-primary) 30%, transparent);');
		expect(theme).toContain('--color-btn-label: var(--color-primary-text);');
		expect(dark).toContain('--color-btn-label: rgb(191, 219, 254);');
		expect(theme).toContain('--color-btn-ghost-fill: color-mix(in srgb, var(--color-text) 9%, transparent);');
		expect(dark).toContain('--color-btn-ghost-fill: color-mix(in srgb, var(--color-text) 14%, transparent);');
		expect(theme).toContain('--color-btn-ghost-fill-hover: color-mix(in srgb, var(--color-text) 16%, transparent);');
		expect(dark).toContain('--color-btn-ghost-fill-hover: color-mix(in srgb, var(--color-text) 24%, transparent);');
		expect(theme).toContain('--color-btn-pressed-fill: color-mix(in srgb, var(--color-primary) 30%, transparent);');
		expect(dark).toContain('--color-btn-pressed-fill: color-mix(in srgb, var(--color-primary) 42%, transparent);');
		expect(theme).toContain('--color-btn-pressed-label: rgb(30, 64, 175);');
		expect(dark).toContain('--color-btn-pressed-label: rgb(191, 219, 254);');
		expect(theme).toContain('--color-btn-warning-fill: color-mix(in srgb, var(--color-warning) 18%, transparent);');
		expect(theme).toContain('--color-btn-danger-fill: color-mix(in srgb, var(--color-danger) 14%, transparent);');
		expect(theme).toContain('--color-btn-success: rgb(0, 136, 51);');
		expect(dark).toContain('--color-btn-success: var(--color-success);');
		expect(theme).toContain('--color-btn-success-hover: rgb(0, 109, 41);');
		expect(dark).toContain('--color-btn-success-hover: color-mix(in srgb, black 12%, var(--color-success));');
		expect(theme).toContain('--color-on-btn-success: var(--color-on-primary);');
		expect(dark).toContain('--color-on-btn-success: rgb(17, 24, 39);');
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
