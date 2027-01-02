import { describe, it, expect } from 'vitest';
import { COLOR_SCHEMES } from '$lib/themes/builtin-schemes';

const DARK_ONLY_IDS = [
	'glass',
	'cinema',
	'gaming',
	'royale',
	'lcars',
	'tactical',
	'craft',
	'terminal',
	'blockbuster',
	'hollywood-video-v2'
];

describe('COLOR_SCHEMES', () => {
	it('every scheme has required fields', () => {
		for (const scheme of COLOR_SCHEMES) {
			expect(scheme.id).toBeTypeOf('string');
			expect(scheme.label).toBeTypeOf('string');
			expect(scheme.swatch).toBeTypeOf('string');
			expect(scheme.tokens).toBeTypeOf('object');
			expect(Object.keys(scheme.tokens).length).toBeGreaterThan(0);
		}
	});

	it('mode values are only light, dark, or undefined', () => {
		for (const scheme of COLOR_SCHEMES) {
			if (scheme.mode !== undefined) {
				expect(['light', 'dark']).toContain(scheme.mode);
			}
		}
	});

	it('all dark-only themes have mode: dark', () => {
		for (const id of DARK_ONLY_IDS) {
			const scheme = COLOR_SCHEMES.find((s) => s.id === id);
			expect(scheme, `scheme '${id}' should exist`).toBeDefined();
			expect(scheme!.mode, `scheme '${id}' should be dark`).toBe('dark');
		}
	});

	it('no scheme carries the removed primary alias tokens', () => {
		const removed = [
			'--color-primary-dark',
			'--color-primary-light-bg',
			'--color-primary-light-bg-dark',
			'--color-primary-border'
		];
		for (const scheme of COLOR_SCHEMES) {
			for (const token of removed) {
				expect(scheme.tokens, `${scheme.id} ${token}`).not.toHaveProperty(token);
			}
		}
	});

	it('no schemes have a forceDark property', () => {
		for (const scheme of COLOR_SCHEMES) {
			expect((scheme as unknown as Record<string, unknown>).forceDark).toBeUndefined();
		}
	});

	it('has at least one scheme without mode (user-selectable theme)', () => {
		const unlocked = COLOR_SCHEMES.filter((s) => s.mode === undefined);
		expect(unlocked.length).toBeGreaterThan(0);
	});

	it('every id is unique', () => {
		const ids = COLOR_SCHEMES.map((s) => s.id);
		expect(new Set(ids).size).toBe(ids.length);
	});

	it('every scheme includes a --radius token', () => {
		for (const scheme of COLOR_SCHEMES) {
			expect(scheme.tokens['--radius'], `scheme '${scheme.id}' should have --radius`).toBeDefined();
		}
	});

	it('--radius values are valid CSS lengths', () => {
		const validPattern = /^(\d+(\.\d+)?(rem|px|em)|0)$/;
		for (const scheme of COLOR_SCHEMES) {
			const radius = scheme.tokens['--radius'];
			expect(radius, `scheme '${scheme.id}' --radius '${radius}' should be a valid CSS length`).toMatch(validPattern);
		}
	});
});

// The Okabe-Ito scheme: the colour-blind-safe palette with black text on every fill
// (docs/plans/2026-12-30-okabe-ito-handoff.md).
describe('okabe-ito', () => {
	const okabe = COLOR_SCHEMES.find((s) => s.id === 'okabe-ito')!;

	it('is a both-modes scheme with the Okabe blue swatch', () => {
		expect(okabe.label).toBe('Okabe-Ito');
		expect(okabe.mode).toBeUndefined();
		expect(okabe.swatch).toBe('#0072B2');
		expect(okabe.tokens['--color-primary']).toBe('rgb(0, 114, 178)');
	});

	it.each([
		['scanning', 'rgb(86, 180, 233)'],
		['ripping', 'rgb(0, 148, 231)'],
		['transcoding', 'rgb(245, 145, 200)'],
		['finishing', 'rgb(255, 176, 0)'],
		['waiting', 'rgb(240, 228, 66)'],
		['success', 'rgb(0, 205, 149)'],
		['error', 'rgb(255, 113, 0)']
	])('status %s is %s with black text, in both modes', (status, rgb) => {
		expect(okabe.tokens[`--color-status-${status}`]).toBe(rgb);
		expect(okabe.tokens[`--color-status-${status}-dark`]).toBeUndefined();
		expect(okabe.tokens['--color-on-status']).toBe('rgb(0, 0, 0)');
	});

	it('the deep shades equal their bright twins so the large badge matches the small ones', () => {
		for (const [deep, status] of [
			['identifying', 'scanning'],
			['waiting', 'waiting'],
			['active', 'ripping'],
			['processing', 'transcoding'],
			['success', 'success'],
			['error', 'error']
		]) {
			expect(okabe.tokens[`--color-status-deep-${deep}`], deep).toBe(okabe.tokens[`--color-status-${status}`]);
		}
	});

	it.each([
		['success', 'rgb(0, 205, 149)', 'rgb(0, 122, 89)', 'rgb(0, 120, 87)'],
		['warning', 'rgb(240, 228, 66)', 'rgb(111, 106, 31)', 'rgb(111, 106, 31)'],
		['danger', 'rgb(255, 113, 0)', 'rgb(176, 78, 0)', 'rgb(167, 74, 0)'],
		['info', 'rgb(86, 180, 233)', 'rgb(3, 100, 157)', 'rgb(3, 100, 157)']
	])(
		'%s fills bright in both modes; its text is a dark shade in light and the bright colour in dark',
		(tone, bright, darkShade, onSoft) => {
			expect(okabe.tokens[`--color-${tone}`]).toBe(bright);
			expect(okabe.tokens[`--color-${tone}-dark`]).toBeUndefined();
			expect(okabe.tokens[`--color-${tone}-text`]).toBe(darkShade);
			expect(okabe.tokens[`--color-${tone}-text-dark`]).toBe(bright);
			// The soft fill is a tint, never the bright fill: components lay tone text and body
			// text over it, and read the on-soft colour on plain surfaces too.
			expect(okabe.tokens[`--color-${tone}-soft`]).not.toBe(bright);
			expect(okabe.tokens[`--color-${tone}-soft-dark`]).not.toBe(bright);
			expect(okabe.tokens[`--color-${tone}-soft-dark`]).not.toBe(okabe.tokens[`--color-${tone}-soft`]);
			// On the tint the text is the dark shade, or a step darker where the tint needs it for 4.5:1.
			expect(okabe.tokens[`--color-on-${tone}-soft`]).toBe(onSoft);
			expect(okabe.tokens[`--color-on-${tone}-soft-dark`]).toBe(bright);
		}
	);

	it('inherits the text ladder from tokens.css', () => {
		for (const role of ['text-muted', 'text-muted-dark', 'text-faint', 'text-faint-dark']) {
			expect(okabe.tokens[`--color-${role}`], role).toBeUndefined();
		}
	});

	it('text on a tone fill is black in both modes, and the neutral strong border is the chip grey', () => {
		expect(okabe.tokens['--color-on-tone']).toBe('rgb(0, 0, 0)');
		// The deep status shades are the bright fills here, so the hero badge's text is black too.
		expect(okabe.tokens['--color-on-status-deep']).toBe('rgb(0, 0, 0)');
		expect(okabe.tokens['--color-on-tone-dark']).toBeUndefined();
		expect(okabe.tokens['--color-border-strong']).toBe('rgb(209, 213, 219)');
		expect(okabe.tokens['--color-border-strong-dark']).toBe('rgb(75, 85, 99)');
	});

	it('the Default fixes keep this scheme as it is: body text on the pills, tag text on the accent roles, black on the tiles, raised tone buttons', () => {
		for (const status of ['scanning', 'ripping', 'transcoding', 'finishing', 'waiting', 'success', 'error']) {
			expect(okabe.tokens[`--color-status-${status}-text`], status).toBe(okabe.tokens['--color-text']);
			expect(okabe.tokens[`--color-status-${status}-text-dark`], status).toBe(okabe.tokens['--color-text-dark']);
			expect(okabe.tokens[`--color-on-status-${status}`], status).toBe('rgb(0, 0, 0)');
		}
		expect(okabe.tokens['--color-accent-3-text']).toBe(okabe.tokens['--color-on-tag-tv']);
		expect(okabe.tokens['--color-accent-4-text']).toBe(okabe.tokens['--color-on-tag-video']);
		expect(okabe.tokens['--color-accent-4-text-dark']).toBe(okabe.tokens['--color-on-tag-video-dark']);
		expect(okabe.tokens['--color-btn-success']).toBe(okabe.tokens['--color-success']);
		expect(okabe.tokens['--color-btn-success-hover']).toBe('rgb(0, 180, 131)');
		expect(okabe.tokens['--color-on-btn-success']).toBe('rgb(0, 0, 0)');
		for (const tone of ['warning', 'danger']) {
			expect(okabe.tokens[`--color-btn-${tone}-fill`]).toBe(okabe.tokens['--color-surface-raised']);
			expect(okabe.tokens[`--color-btn-${tone}-fill-dark`]).toBe(okabe.tokens['--color-surface-raised-dark']);
		}
		for (const role of [
			'toggle-off',
			'btn-fill',
			'btn-label',
			'btn-ghost-fill',
			'btn-pressed-fill',
			'btn-pressed-label'
		]) {
			expect(okabe.tokens[`--color-${role}`], role).toBeUndefined();
		}
	});

	it('text on every tag is black', () => {
		for (const tag of ['movie', 'tv', 'music', 'iso', 'data']) {
			expect(okabe.tokens[`--color-on-tag-${tag}`], tag).toBe('rgb(0, 0, 0)');
		}
		expect(okabe.tokens['--color-tag-movie']).toBe(okabe.tokens['--color-status-ripping']);
	});

	it('the Video soft tag is a sky tint with secondary text in each mode, as the sheet draws it', () => {
		expect(okabe.tokens['--color-tag-video']).toBe(okabe.tokens['--color-info-soft']);
		expect(okabe.tokens['--color-tag-video-dark']).toBe(okabe.tokens['--color-info-soft-dark']);
		expect(okabe.tokens['--color-on-tag-video']).toBe(okabe.tokens['--color-text-secondary']);
		expect(okabe.tokens['--color-on-tag-video-dark']).toBe(okabe.tokens['--color-text-secondary-dark']);
	});

	it('every -dark twin has a base role and every value is an rgb() or rem literal', () => {
		for (const [name, value] of Object.entries(okabe.tokens)) {
			if (name.endsWith('-dark')) expect(okabe.tokens[name.slice(0, -5)], name).toBeDefined();
			expect(value, name).toMatch(/^(rgb\(\d+, \d+, \d+\)|\d*\.?\d+rem)$/);
		}
	});
});
