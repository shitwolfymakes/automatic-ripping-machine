import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const css = readFileSync(resolve(__dirname, '../components/tooltip.css'), 'utf8');
const rule = (selector: string) => css.slice(css.indexOf(`${selector} {`)).split('}')[0];

describe('tooltip.css', () => {
	it('a hidden tooltip takes no box, so a scrolling table never scrolls to it', () => {
		expect(rule('	.tooltip')).toMatch(/display: none;/);
		expect(rule('	.tooltip')).not.toMatch(/visibility: hidden/);
	});
});
