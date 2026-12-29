import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const css = readFileSync(resolve(__dirname, '../components/fact-columns.css'), 'utf8');
const rule = (selector: string) => {
	const at = css.indexOf(`${selector} {`);
	expect(at, selector).toBeGreaterThan(-1);
	return css.slice(at).split('}')[0];
};

describe('fact-columns.css', () => {
	it('lays the columns side by side with a hairline between them', () => {
		expect(rule('.fact-columns-groups')).toMatch(/grid-template-columns: repeat\(3, minmax\(0, 1fr\)\);/);
		expect(rule('.fact-columns-group + .fact-columns-group')).toMatch(/border-left: 1px solid var\(--color-border\);/);
	});

	it('draws a hairline under each row', () => {
		expect(rule('.fact-columns-row')).toMatch(/border-bottom: 1px solid var\(--color-border\);/);
	});

	it('shows the whole poster at the slot width, never cropping it', () => {
		const poster = rule('.fact-columns-poster');
		expect(poster).toMatch(/width: 7.5rem;/);
		expect(poster).toMatch(/height: auto;/);
		expect(poster).toMatch(/object-fit: contain;/);
		expect(poster).not.toMatch(/object-fit: cover|aspect-ratio/);
	});

	it('gives the empty slot a 2:3 shape, square on a CD', () => {
		expect(rule('.fact-columns-poster-empty')).toMatch(/aspect-ratio: 2 \/ 3;/);
		expect(rule(".fact-columns[data-disc-type='cd'] .fact-columns-poster-empty")).toMatch(/aspect-ratio: 1 \/ 1;/);
	});

	it('stacks the columns below 1024px', () => {
		const media = css.slice(css.indexOf('@media (max-width: 1023.98px)'));
		expect(media.length).toBeGreaterThan(0);
		expect(media).toMatch(/\.fact-columns-groups {\s*grid-template-columns: minmax\(0, 1fr\);/);
	});
});
