import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { ruleBlocks } from '$lib/testing/source-files';

const css = readFileSync(resolve(__dirname, '../components/button.css'), 'utf8');
const rule = (selector: string) => {
	const at = css.indexOf(`${selector} {`);
	expect(at, selector).toBeGreaterThan(-1);
	return css.slice(at).split('}')[0];
};

describe('button disabled state', () => {
	it('every disabled selector leaves a busy button alone: busy keeps its colours', () => {
		const disabledSelectors = ruleBlocks(css)
			.map((r) => r.selector)
			.filter((s) => !s.startsWith('[dir='))
			.flatMap((s) => s.split(','))
			.map((s) => s.trim())
			.filter((s) => /:disabled|aria-disabled/.test(s));
		expect(disabledSelectors.length).toBeGreaterThan(3);
		for (const s of disabledSelectors) expect(s, s).toMatch(/:not\(\[data-busy='true'\]\)/);
	});

	it('the header lists aria-disabled among the states', () => {
		expect(css.split('@layer')[0]).toMatch(/\[aria-disabled="true"\]/);
	});
});

// The 31 December handoff: every button is a soft fill with no border and one radius, on the
// button tokens so a scheme can retune it and the contrast audit can read every label.
describe('button fills', () => {
	it('the default button is the primary tint under the link colour, with no border and the one radius', () => {
		const btn = rule('.btn');
		expect(btn).toMatch(/background: var\(--color-btn-fill\);/);
		expect(btn).toMatch(/color: var\(--color-btn-label\);/);
		expect(btn).toMatch(/border: 0;/);
		expect(btn).toMatch(/border-radius: var\(--radius-md\);/);
		expect(rule('.btn:hover')).toMatch(/background: var\(--color-btn-fill-hover\);/);
	});

	it('no rule draws a border in a colour: the fills carry the shape', () => {
		expect(css).not.toMatch(/border(?:-color)?:\s*(?!0;|transparent)[^;]*(?:var\(|color-mix|rgb)/);
	});

	it('the primary button keeps its fill and takes the shared radius', () => {
		const primary = rule('.btn-primary');
		expect(primary).toMatch(/background: var\(--color-primary\);/);
		expect(primary).toMatch(/color: var\(--color-on-primary\);/);
		expect(primary).not.toMatch(/border-radius/);
	});

	it('the success button is the solid success green under its label, darker on hover', () => {
		const success = rule('.btn-success');
		expect(success).toMatch(/background: var\(--color-btn-success\);/);
		expect(success).toMatch(/color: var\(--color-on-btn-success\);/);
		expect(rule('.btn-success:hover')).toMatch(/background: var\(--color-btn-success-hover\);/);
	});

	it.each([
		['warning', 30],
		['danger', 28]
	])('the %s button is its tone fill under the on-soft text, the tone at %i%% on hover', (tone, hover) => {
		const r = rule(`.btn-${tone}`);
		expect(r).toContain(`background: var(--color-btn-${tone}-fill);`);
		expect(r).toContain(`color: var(--color-on-${tone}-soft);`);
		expect(rule(`.btn-${tone}:hover`)).toContain(
			`background: color-mix(in srgb, var(--color-${tone}) ${hover}%, transparent);`
		);
	});

	it('the ghost and icon buttons are the grey ghost fill; the icon button is 28px on the shared radius', () => {
		const ghost = rule('.btn-ghost');
		expect(ghost).toMatch(/background: var\(--color-btn-ghost-fill\);/);
		expect(ghost).toMatch(/color: var\(--color-text\);/);
		expect(rule('.btn-ghost:hover')).toMatch(/background: var\(--color-btn-ghost-fill-hover\);/);
		const icon = rule('.btn-icon');
		expect(icon).toMatch(/padding: 0\.375rem;/);
		expect(icon).toMatch(/border-radius: var\(--radius-md\);/);
		expect(icon).toMatch(/background: var\(--color-btn-ghost-fill\);/);
		const svg = rule('.btn-icon svg');
		expect(svg).toMatch(/width: 1rem;/);
		expect(svg).toMatch(/height: 1rem;/);
	});

	it('a destructive icon button turns to the danger fill and text on hover', () => {
		const r = rule('.btn-icon.btn-danger:hover');
		expect(r).toMatch(/background: color-mix\(in srgb, var\(--color-danger\) 28%, transparent\);/);
		expect(r).toMatch(/color: var\(--color-on-danger-soft\);/);
	});

	it('a pressed button is the pressed fill and label with a 2px inset ring, bold, and a tick before the label', () => {
		const pressed = rule(".btn[aria-pressed='true']");
		expect(pressed).toMatch(/background: var\(--color-btn-pressed-fill\);/);
		expect(pressed).toMatch(/color: var\(--color-btn-pressed-label\);/);
		expect(pressed).toMatch(/box-shadow: inset 0 0 0 2px var\(--color-primary-text\);/);
		expect(pressed).toMatch(/font-weight: 600;/);
		const tick = rule(".btn[aria-pressed='true']::before");
		expect(tick).toMatch(/content: '';/);
		expect(tick).toMatch(/background: currentColor;/);
		expect(tick).toMatch(/mask: url\("data:image\/svg\+xml,/);
	});

	it('the link button has no box and the small button keeps its size', () => {
		expect(rule('.btn-link')).toMatch(/background: none;/);
		expect(rule('.btn-sm')).toMatch(/min-height: var\(--control-h-sm\);/);
	});
});
