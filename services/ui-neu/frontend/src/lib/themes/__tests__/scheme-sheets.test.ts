import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

// The static scheme sheets that react to the tone and sidebar changes.
const sheet = (id: string) => readFileSync(resolve(__dirname, `../../../../static/themes/${id}.css`), 'utf8');
const block = (css: string, selector: string) => {
	// the last occurrence: a sheet may quote its own selector in an earlier comment
	const at = css.lastIndexOf(selector);
	expect(at, selector).toBeGreaterThanOrEqual(0);
	return css.slice(at, css.indexOf('}', at));
};

describe('scheme sheets', () => {
	it('LCARS sets the warning text token black where it sets the warning fill black', () => {
		// --color-warning-text aliases the fill at :root, so a subtree override of the fill
		// does not reach it: the header cell run must set both.
		const cells = block(sheet('lcars'), '[data-scheme="lcars"] header > .hidden.lg\\:flex {');
		expect(cells).toContain('--color-warning: #000;');
		expect(cells).toContain('--color-warning-text: #000;');
	});

	it.each([
		['craft', '#ff5555'],
		['gaming', '#bc13fe'],
		['royale', '#f8fb11'],
		['tactical', '#64ffda'],
		['terminal', 'rgb(57 255 20)']
	])('%s colours the CPU temperature readout through its hook, not through accent-1', (id, colour) => {
		const css = sheet(id);
		expect(block(css, `[data-scheme="${id}"] [data-cpu-temp] {`)).toContain(`color: ${colour};`);
		expect(css).not.toContain('--color-accent-1');
	});
});
