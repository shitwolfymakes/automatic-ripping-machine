import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const css = readFileSync(resolve(__dirname, '../components/tabs.css'), 'utf8');
const rule = (selector: string) => {
	const at = css.indexOf(`\t${selector} {`);
	expect(at, selector).toBeGreaterThan(-1);
	return css.slice(at).split('}')[0];
};

describe('tabs.css folder tabs', () => {
	it('the frame clips its content, as the design card does', () => {
		expect(rule('.tab-frame')).toMatch(/overflow: hidden;/);
		expect(rule('.tab-frame')).toMatch(/border: 1px solid var\(--color-border\);/);
	});

	it('the folder strip is a band the selected tab opens out of', () => {
		expect(rule('.tabs-folder')).toMatch(/background: var\(--color-page\);/);
		expect(rule('.tabs-folder')).toMatch(/overflow: visible;/);
		expect(rule('.tabs-folder .tabs-tab')).toMatch(/flex: 1 1 0%;/);
		const selected = css.slice(css.indexOf(".tabs-folder .tabs-tab[aria-selected='true']")).split('}')[0];
		expect(selected).toMatch(/margin-bottom: -1px;/);
		expect(selected).toMatch(/background: var\(--color-surface\);/);
	});

	it('the panel inside the frame draws no border of its own', () => {
		expect(rule('.tab-panel')).not.toMatch(/border/);
	});
});
