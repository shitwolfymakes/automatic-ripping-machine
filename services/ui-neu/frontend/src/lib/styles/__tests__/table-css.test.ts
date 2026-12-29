import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const css = readFileSync(resolve(__dirname, '../components/table.css'), 'utf8');
const rule = (selector: string) => css.slice(css.indexOf(`${selector} {`)).split('}')[0];

describe('table.css', () => {
	it('a heading anchors its sr-only label, so the label scrolls with a wide table, not the page', () => {
		expect(rule('	.table-header')).toMatch(/position: relative;/);
	});
});
