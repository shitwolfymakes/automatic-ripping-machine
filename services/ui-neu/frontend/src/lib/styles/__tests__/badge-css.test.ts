import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const badge = readFileSync(resolve(__dirname, '../components/badge.css'), 'utf8');
const rule = (selector: string) => {
	const at = badge.indexOf(`${selector} {`);
	expect(at, selector).toBeGreaterThan(-1);
	return badge.slice(at).split('}')[0];
};

// The one rule that tints every status with a colour of its own.
const colouredStatus = () => {
	const at = badge.indexOf('.badge-status:is(');
	expect(at).toBeGreaterThan(-1);
	return badge.slice(at).split('}')[0];
};

// Each status key, the token it tints with and the aliases that share it.
const STATUSES: [string, string[]][] = [
	['scanning', ['scanning']],
	['ripping', ['ripping', 'active']],
	['transcoding', ['transcoding', 'processing']],
	['finishing', ['finishing']],
	['waiting', ['waiting', 'warning']],
	['success', ['success', 'completed']],
	['error', ['error', 'failed']]
];

describe('badge-status: the small status pill', () => {
	it('tints the pill with its status colour at --badge-status-tint and drops the neutral ring', () => {
		const coloured = colouredStatus();
		expect(coloured).toMatch(
			/background: color-mix\(in srgb, var\(--pill-status\) var\(--badge-status-tint\), transparent\);/
		);
		expect(coloured).toMatch(/box-shadow: none;/);
		expect(coloured).toMatch(/gap: 0\.3125rem;/);
		expect(coloured).not.toMatch(/color: var\(--color-on-status\);/);
	});

	it('draws a 7px dot of the status colour before the label', () => {
		const at = badge.indexOf('.badge-status:is(');
		const dot = badge.slice(badge.indexOf(')::before {', at)).split('}')[0];
		expect(dot).toMatch(/content: '';/);
		expect(dot).toMatch(/width: 0\.4375rem;/);
		expect(dot).toMatch(/height: 0\.4375rem;/);
		expect(dot).toMatch(/border-radius: 9999px;/);
		expect(dot).toMatch(/background: var\(--pill-status\);/);
	});

	it.each(STATUSES)('%s sets --pill-status and its own text role for %s', (status, keys) => {
		const selector = keys.map((k) => `.badge-status[data-status='${k}']`).join(',\n\t');
		const r = rule(selector);
		expect(r).toMatch(new RegExp(`--pill-status: var\\(--color-status-${status}\\);`));
		expect(r).toMatch(new RegExp(`color: var\\(--color-status-${status}-text\\);`));
		expect(r).not.toMatch(/background:/);
	});

	it('the neutral pill (unknown, queued, abandoned) keeps the quiet outlined look and no dot', () => {
		const neutral = rule('.badge-status');
		expect(neutral).toMatch(/background: var\(--color-surface-raised\);/);
		expect(neutral).toMatch(/color: var\(--color-text-secondary\);/);
		expect(neutral).toMatch(/box-shadow: inset 0 0 0 1px var\(--color-border-strong\);/);
		expect(badge).not.toMatch(/\.badge-status::before/);
	});
});

describe('badge-<tone>: the tone badges', () => {
	it.each(['danger', 'warning', 'success', 'info'])(
		'%s is the soft fill under the on-soft text, with a 1px edge of that text at 35%',
		(tone) => {
			const r = rule(`.badge-${tone}`);
			expect(r).toMatch(new RegExp(`background: var\\(--color-${tone}-soft\\);`));
			expect(r).toMatch(new RegExp(`color: var\\(--color-on-${tone}-soft\\);`));
			expect(r).toMatch(
				new RegExp(
					`box-shadow: inset 0 0 0 1px color-mix\\(in srgb, var\\(--color-on-${tone}-soft\\) 35%, transparent\\);`
				)
			);
			expect(r).not.toMatch(new RegExp(`var\\(--color-${tone}\\)`));
		}
	);
});
