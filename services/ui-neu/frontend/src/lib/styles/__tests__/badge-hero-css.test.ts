import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const badge = readFileSync(resolve(__dirname, '../components/badge.css'), 'utf8');
const tokens = readFileSync(resolve(__dirname, '../tokens.css'), 'utf8');
const rule = (css: string, selector: string) => {
	const at = css.indexOf(`${selector} {`);
	expect(at, selector).toBeGreaterThan(-1);
	return css.slice(at).split('}')[0];
};

// The one rule that colours every status with a fill of its own.
const colouredStatus = () => {
	const at = badge.indexOf('.badge-status:is(');
	expect(at).toBeGreaterThan(-1);
	return badge.slice(at).split('}')[0];
};

// The job editor design's States board: a deep shade per status, so white text reads (4.5:1 or more).
const SHADES: [string, string, string][] = [
	['scanning', 'identifying', 'rgb(14, 116, 144)'],
	['warning', 'waiting', 'rgb(161, 98, 7)'],
	['active', 'active', 'rgb(37, 99, 235)'],
	['processing', 'processing', 'rgb(124, 58, 237)'],
	['success', 'success', 'rgb(21, 128, 61)'],
	['error', 'error', 'rgb(220, 38, 38)']
];

describe('badge-hero colours', () => {
	it.each(SHADES)('data-status %s takes --color-status-deep-%s, %s', (status, token, rgb) => {
		expect(tokens).toContain(`--color-status-deep-${token}: ${rgb};`);
		expect(rule(badge, `.badge-hero[data-status='${status}']`)).toMatch(
			new RegExp(`background: var\\(--color-status-deep-${token}\\);`)
		);
	});

	it('a coloured status fill prints --color-on-status; the deep shades print --color-on-status-deep', () => {
		expect(colouredStatus()).toMatch(/\[data-status='scanning'\]/);
		expect(colouredStatus()).toMatch(/color: var\(--color-on-status\);/);
		// two classes: it has to outrank .badge-status:is([data-status=...]), which sets --color-on-status
		expect(rule(badge, '.badge-status.badge-hero')).toMatch(/color: var\(--color-on-status-deep\);/);
		expect(badge).not.toMatch(/\.badge-hero \{[^}]*--color-on-status\)/);
	});

	it('the small neutral status badge is quiet and outlined, like the hero one: no grey passes under one text colour in both modes', () => {
		const neutral = rule(badge, '.badge-status');
		expect(neutral).toMatch(/background: var\(--color-surface-raised\);/);
		expect(neutral).toMatch(/color: var\(--color-text-secondary\);/);
		expect(neutral).toMatch(/box-shadow: inset 0 0 0 1px var\(--color-border-strong\);/);
		expect(neutral).not.toMatch(/text-faint/);
		expect(colouredStatus()).toMatch(/box-shadow: none;/);
		expect(badge).not.toMatch(/\.badge-status \{[^}]*--color-on-primary/);
	});

	it('any other status is a quiet outlined badge', () => {
		const quiet = rule(badge, ".badge-hero[data-status='unknown']");
		expect(quiet).toMatch(/background: var\(--color-surface-raised\);/);
		expect(quiet).toMatch(/border: 1px solid var\(--color-border-strong\);/);
		expect(quiet).toMatch(/color: var\(--color-text-secondary\);/);
	});

	it('reads in large bold type, as the design draws it', () => {
		const hero = rule(badge, '.badge-hero');
		expect(hero).toMatch(/font-size: 1.375rem;/);
		expect(hero).toMatch(/font-weight: 700;/);
	});
});
