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

	// These sheets are unlayered, so a rule here outranks the blocks' @layer components rules:
	// what a sheet forces on a pill or a button has to carry the block's states itself.
	it('winamp-97 keeps its status pills solid under the dark text it forces, with no dot', () => {
		const css = sheet('winamp-97');
		const pill = block(css, "[data-scheme='winamp-97'] .badge-status[data-status='success'] {");
		expect(pill).toContain('color: rgb(10, 12, 20) !important;');
		expect(pill).toContain('background: var(--pill-status);');
		expect(block(css, "[data-scheme='winamp-97'] .badge-status[data-status='success']::before {")).toContain(
			'content: none;'
		);
	});

	it('winamp-97 draws a disabled button as a flat plate after every rule that forces a face, a busy one excepted', () => {
		const css = sheet('winamp-97');
		const selector = "[data-scheme='winamp-97'] button:disabled:not([data-busy='true']),";
		const disabled = block(css, selector);
		expect(disabled).toMatch(/background: rgb\(\d+, \d+, \d+\) !important;/);
		expect(disabled).toMatch(/color: rgb\(\d+, \d+, \d+\) !important;/);
		expect(disabled).toContain('box-shadow: none !important;');
		// later in the sheet than the faces it overrides: they tie or lose on specificity only if earlier
		for (const face of ["[data-scheme='winamp-97'] button,", "[data-scheme='winamp-97'] .btn-primary,"]) {
			expect(css.indexOf(face), face).toBeGreaterThan(-1);
			expect(css.lastIndexOf(selector)).toBeGreaterThan(css.lastIndexOf(face));
		}
	});

	it.each([
		'[data-scheme="lcars"] main .btn-primary',
		'[data-scheme="lcars"] main .btn-danger',
		'[data-scheme="lcars"] main .btn-warning',
		'[data-scheme="lcars"] main .page-header .btn'
	])('LCARS paints %s only while it is enabled, so the shared disabled look shows', (selector) => {
		const css = sheet('lcars');
		expect(block(css, `${selector}:not(:disabled)`)).toMatch(/background: /);
		const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
		for (const rule of css.matchAll(new RegExp(`${escaped}(?![-\\w])([^{,]*)[{,][^}]*}`, 'g'))) {
			if (/(?<![-\w])(background|color):/.test(rule[0])) expect(rule[0]).toContain(':not(:disabled)');
		}
	});
});
