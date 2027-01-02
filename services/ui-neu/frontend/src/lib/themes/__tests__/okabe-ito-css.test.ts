import { describe, it, expect } from 'vitest';
import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { COLOR_SCHEMES } from '$lib/themes/builtin-schemes';

// The scheme's sheet carries shape only (its colours are tokens in the entry),
// ships as a static asset and is mirrored in the entry's css string.
const path = resolve(__dirname, '../../../../static/themes/okabe-ito.css');
const css = existsSync(path) ? readFileSync(path, 'utf8') : '';
const okabe = COLOR_SCHEMES.find((s) => s.id === 'okabe-ito')!;

describe('okabe-ito.css', () => {
	it('ships the same CSS in the static file and the entry', () => {
		expect(css.length).toBeGreaterThan(0);
		expect(okabe.css).toBe(css);
	});

	it('never reads a -soft token: the soft fills are tints that components lay text over', () => {
		expect(css).not.toMatch(/--color-(?:danger|warning|success|info)-soft/);
	});

	it('writes no !important and targets no component-local class', () => {
		expect(css).not.toContain('!important');
		expect(css).not.toMatch(/\.(drive-card|stage-rail|status-strip|disc-review|job-card)-/);
	});

	it('leaves disabled buttons to button.css: the tone button rules step aside with :not(:disabled)', () => {
		expect(css).not.toMatch(/\.btn-(?:danger|warning):disabled/);
		expect(css).not.toContain('data-busy');
	});

	it('keeps the tone badges solid: the bright tone fill under its on-tone text, no edge', () => {
		for (const tone of ['danger', 'warning', 'success', 'info']) {
			const at = css.indexOf(`[data-scheme="okabe-ito"] .badge-${tone} {`);
			expect(at, tone).toBeGreaterThan(-1);
			const body = css.slice(at, css.indexOf('}', at));
			expect(body).toContain(`background: var(--color-${tone});`);
			expect(body).toContain(`color: var(--color-on-${tone});`);
			expect(body).toContain('box-shadow: none;');
		}
	});

	it('leaves the info notice to the base stylesheet: a quiet box in every scheme', () => {
		expect(css).not.toMatch(/\.alert-info\b/);
		expect(css).not.toMatch(/\.alert,\n/);
		expect(css).not.toMatch(/\] \.alert a\b/);
		expect(css).not.toMatch(/\] \.alert \.btn/);
	});

	it.each(['warning', 'danger', 'success'])('names the %s notice in the black link and button rules', (tone) => {
		expect(css).toContain(`[data-scheme="okabe-ito"] .alert-${tone} a`);
		expect(css).toContain(`[data-scheme="okabe-ito"] .alert-${tone} .btn:not(.btn-danger, .btn-warning)`);
		expect(css).toContain(
			`[data-scheme="okabe-ito"] .alert-${tone} .btn:not(.btn-danger, .btn-warning, .btn-ghost, .btn-link)`
		);
	});

	it('draws the md tile progress as a strip along the tile foot, so the label never sits on the fill', () => {
		const sel = '[data-scheme="okabe-ito"][data-scheme] [data-stage-rail][data-size="md"] [data-rail-bar] > span {';
		const at = css.indexOf(sel);
		expect(at).toBeGreaterThan(-1);
		const body = css.slice(at, css.indexOf('}', at));
		expect(body).toMatch(/top: auto;/);
		expect(body).toMatch(/height: 0\.375rem;/);
	});

	it('leaves the md strip the base colour: the tile is the stage colour, so a strip of --hue would not show', () => {
		const sel = '[data-scheme="okabe-ito"][data-scheme] [data-stage-rail][data-size="md"] [data-rail-bar] > span {';
		const body = css.slice(css.indexOf(sel), css.indexOf('}', css.indexOf(sel)));
		expect(body).not.toMatch(/background/);
	});

	it.each([
		['[data-scheme="okabe-ito"] .alert-warning a,', 'color: var(--color-on-status)'],
		['[data-scheme="okabe-ito"] .alert-success .btn:not(.btn-danger, .btn-warning) {', 'color: var(--color-on-status)'],
		['[data-scheme="okabe-ito"] .alert-warning', 'background: var(--color-status-waiting)'],
		['[data-scheme="okabe-ito"] .alert-danger', 'color: var(--color-on-status)'],
		['[data-scheme="okabe-ito"] .alert-danger', 'border-color: var(--color-status-error)'],
		['[data-scheme="okabe-ito"] .badge-imdb', 'background: var(--color-status-waiting)'],
		[':root[data-scheme="okabe-ito"]:not(.dark) .badge-status', '--badge-status-tint: 16%'],
		['[data-scheme="okabe-ito"] .chip-danger', 'background: var(--color-surface-raised)'],
		['[data-scheme="okabe-ito"] .status-dot', 'width: 0.625rem'],
		['[data-scheme="okabe-ito"] .stat-danger .stat-value::before', 'background: var(--color-status-error)'],
		['[data-scheme="okabe-ito"] .stat-processing .stat-value::before', 'background: var(--color-status-transcoding)'],
		['[data-scheme="okabe-ito"][data-scheme] [data-status-strip][data-marked]', 'border: 1.5px solid'],
		[
			'[data-scheme="okabe-ito"][data-scheme] [data-status-strip][data-marked][data-tone="warning"]',
			'border-color: var(--color-status-waiting)'
		],
		[
			':root[data-scheme="okabe-ito"]:not(.dark) [data-status-strip][data-marked][data-tone="warning"]',
			'box-shadow: 0 0 0 1px rgb(17, 24, 39)'
		],
		[
			'[data-scheme="okabe-ito"][data-scheme] [data-stage-rail][data-size="sm"] :is([data-state="active"], [data-state="attention"], [data-state="failed"]) [data-rail-bar]',
			'height: 0.625rem'
		],
		[
			'[data-scheme="okabe-ito"][data-scheme] [data-stage-rail][data-size="md"] [data-rail-bar] > span',
			'animation: none'
		],
		[
			'[data-scheme="okabe-ito"][data-scheme] [data-stage-rail][data-size="sm"] [data-rail-bar] > span',
			'animation: none'
		],
		['[data-scheme="okabe-ito"] .btn-danger:not(:disabled) {', 'border: 1.5px solid var(--color-danger)'],
		['[data-scheme="okabe-ito"] .btn-warning:not(:disabled) {', 'border: 1.5px solid var(--color-warning)'],
		['[data-scheme="okabe-ito"] .btn-danger:not(:disabled):hover', 'color: var(--color-on-tone)'],
		[
			'[data-scheme="okabe-ito"][data-scheme] [role="switch"][aria-checked="false"] > .toggle .toggle-thumb',
			'background: var(--color-on-tone)'
		],
		['[data-scheme="okabe-ito"][data-scheme] .data-table-tag[data-tone="builtin"]', 'background: transparent'],
		[
			'[data-scheme="okabe-ito"][data-scheme] .data-table-tag[data-tone="builtin"]',
			'border: 1px solid var(--color-border-strong)'
		],
		[
			'[data-scheme="okabe-ito"][data-scheme] .data-table-tag[data-tone="builtin"]',
			'color: var(--color-text-secondary)'
		],
		[
			'[data-scheme="okabe-ito"][data-scheme] .data-table-tag[data-tone="custom"]',
			'border: 1px solid var(--color-primary-text)'
		],
		['[data-scheme="okabe-ito"][data-scheme] .data-table-tag[data-tone="custom"]', 'color: var(--color-primary-text)']
	])('%s carries %s', (selector, declaration) => {
		const at = css.indexOf(selector);
		expect(at, selector).toBeGreaterThan(-1);
		expect(css.slice(css.indexOf('{', at), css.indexOf('}', at))).toContain(declaration);
	});
});
