import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const css = readFileSync(resolve(__dirname, '../components/toggle.css'), 'utf8');
const rule = (selector: string) => {
	const at = css.indexOf(`${selector} {`);
	expect(at, selector).toBeGreaterThan(-1);
	return css.slice(at).split('}')[0];
};

describe('toggle.css', () => {
	it('the off track reads --color-toggle-off, a grey that holds 3:1 on the surfaces, not the faint text', () => {
		expect(rule('.toggle')).toMatch(/background: var\(--color-toggle-off\);/);
		expect(css).not.toContain('--color-text-faint');
	});

	it('the on track is primary under the on-primary thumb', () => {
		expect(rule(".toggle[aria-checked='true']")).toMatch(/background: var\(--color-primary\);/);
		expect(rule('.toggle-thumb')).toMatch(/background: var\(--color-on-primary\);/);
	});
});
