import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const css = readFileSync(resolve(__dirname, '../components/field.css'), 'utf8');
const rule = (selector: string) => {
	const at = css.indexOf(`${selector} {`);
	expect(at, selector).toBeGreaterThan(-1);
	return css.slice(at).split('}')[0];
};

describe('field borders', () => {
	it('text fields, selects and text areas read --color-border-field, the role that reaches 3:1 on the surfaces', () => {
		expect(rule('.field-control')).toMatch(/border: 1px solid var\(--color-border-field\);/);
		expect(css).not.toMatch(/\.field-control \{[^}]*--color-border-strong/);
	});

	it('decorative borders keep their roles: the verified form card, the inline value box', () => {
		expect(rule(".form-card[data-state='verified']")).toMatch(/border-color: var\(--color-border-strong\);/);
		expect(rule('.inline-field-value')).toMatch(/border: 1px dashed var\(--color-border\);/);
	});
});
