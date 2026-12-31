import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const css = readFileSync(resolve(__dirname, '../components/alert.css'), 'utf8');

function block(selector: string): string {
	const at = css.indexOf(selector);
	expect(at, selector).toBeGreaterThan(-1);
	return css.slice(css.indexOf('{', at), css.indexOf('}', at));
}

// The info notice is a quiet box in every scheme: raised surface, a 1px border in
// the info colour, body text, the icon alone in the tone. The other tones keep
// their tinted boxes.
describe('alert.css', () => {
	it('draws the info notice as a quiet bordered box with body text', () => {
		const info = block('.alert,\n\t.alert-info {');
		expect(info).toMatch(/background: var\(--color-surface-raised\);/);
		expect(info).toMatch(/border: 1px solid var\(--color-info\);/);
		expect(info).toMatch(/color: var\(--color-text\);/);
	});

	it('colours only the info icon in the tone', () => {
		expect(block('.alert-info .alert-icon {')).toMatch(/color: var\(--color-info-text\);/);
	});

	it('keeps the warning, danger and success notices tinted', () => {
		for (const tone of ['warning', 'danger', 'success']) {
			const b = block(`.alert-${tone} {`);
			expect(b, tone).toMatch(new RegExp(`background: var\\(--color-${tone}-soft\\);`));
			expect(b, tone).toMatch(new RegExp(`color: var\\(--color-on-${tone}-soft\\);`));
		}
	});

	it('marks a link inside a notice: the preflight makes it plain text otherwise', () => {
		const a = block('.alert a {');
		expect(a).toMatch(/text-decoration: underline;/);
		expect(a).toMatch(/font-weight: 600;/);
	});
});
