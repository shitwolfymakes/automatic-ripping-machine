import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const css = readFileSync(resolve(__dirname, '../components/banner.css'), 'utf8');
const rule = (selector: string) => {
	const at = css.indexOf(`${selector} {`);
	expect(at, selector).toBeGreaterThan(-1);
	return css.slice(at).split('}')[0];
};

// The decision banner's shape (the 31 December handoff): a full-width box at
// least 68px tall with a 6px radius, a 2px inset edge in the tone colour and a
// fill of the text at 5% over the card; a 48px leading block in the tone colour
// holding a 24px icon; a 15px/21px bold headline over a 13px/19px secondary
// detail line; actions 12px apart, 18px from the trailing edge and 24px from
// the text.
describe('banner.css', () => {
	it('the box: 68px tall, radius-md, a 2px inset edge in the tone and the text at 5% over the surface', () => {
		const box = rule('.banner');
		expect(box).toMatch(/display: flex;/);
		expect(box).toMatch(/min-height: 4\.25rem;/);
		expect(box).toMatch(/border-radius: var\(--radius-md\);/);
		expect(box).toMatch(/box-shadow: inset 0 0 0 2px var\(--banner-edge\);/);
		expect(box).toMatch(/background: color-mix\(in srgb, var\(--color-text\) 5%, var\(--color-surface\)\);/);
		expect(box).toMatch(/color: var\(--color-text\);/);
	});

	it.each([
		['warning', 'var(--color-status-waiting)', 'var(--color-on-status-waiting)'],
		['info', 'var(--color-primary)', 'var(--color-on-primary)'],
		['danger', 'var(--color-status-deep-error)', 'var(--color-on-status-deep)']
	])('the %s tone sets the edge and block to %s under an icon in %s', (tone, edge, icon) => {
		const r = rule(`.banner-${tone}`);
		expect(r).toContain(`--banner-edge: ${edge};`);
		expect(r).toContain(`--banner-icon: ${icon};`);
	});

	it('the leading block is 48px wide, full height, in the tone colour with the icon colour on it', () => {
		const block = rule('.banner-block');
		expect(block).toMatch(/flex: 0 0 3rem;/);
		expect(block).toMatch(/background: var\(--banner-edge\);/);
		expect(block).toMatch(/color: var\(--banner-icon\);/);
	});

	it('the headline is 15px/21px at weight 700 in body text; the detail 13px/19px in secondary text', () => {
		const headline = rule('.banner-headline');
		expect(headline).toMatch(/font-size: 0\.9375rem;/);
		expect(headline).toMatch(/line-height: 1\.3125rem;/);
		expect(headline).toMatch(/font-weight: 700;/);
		expect(headline).toMatch(/color: var\(--color-text\);/);
		const detail = rule('.banner-detail');
		expect(detail).toMatch(/font-size: 0\.8125rem;/);
		expect(detail).toMatch(/line-height: 1\.1875rem;/);
		expect(detail).toMatch(/color: var\(--color-text-secondary\);/);
	});

	it('a link in the detail is bold, underlined and in the link colour', () => {
		const link = rule('.banner-detail a');
		expect(link).toMatch(/font-weight: 700;/);
		expect(link).toMatch(/text-decoration: underline;/);
		expect(link).toMatch(/color: var\(--color-primary-text\);/);
	});

	it('the actions sit 12px apart, 18px from the trailing edge and 24px from the text, and wrap under it on a phone', () => {
		const actions = rule('.banner-actions');
		expect(actions).toMatch(/gap: 0\.75rem;/);
		expect(actions).toMatch(/padding: 0 1\.125rem 0 1\.5rem;/);
		const at = css.indexOf('@media (max-width: 639px)');
		expect(at).toBeGreaterThan(-1);
		expect(css.slice(at)).toMatch(/\.banner-actions \{[^}]*flex-basis: 100%;/);
	});
});
