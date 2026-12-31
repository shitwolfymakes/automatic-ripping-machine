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

	it('status fills print --color-on-status, the role a scheme sets dark when its fills are bright', () => {
		expect(rule(badge, '.badge-status')).toMatch(/color: var\(--color-on-status\);/);
		expect(rule(badge, '.badge-hero')).toMatch(/color: var\(--color-on-status\);/);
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
