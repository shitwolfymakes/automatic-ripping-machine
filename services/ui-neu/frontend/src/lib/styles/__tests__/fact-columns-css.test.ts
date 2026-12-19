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

	it('gives the poster a 2:3 slot, square on a CD', () => {
		expect(rule('.fact-columns-poster')).toMatch(/width: 7.5rem;/);
		expect(rule(".fact-columns[data-disc-type='cd'] .fact-columns-poster")).toMatch(/aspect-ratio: 1 \/ 1;/);
	});

	it('stacks the columns below 1024px', () => {
		const media = css.slice(css.indexOf('@media (max-width: 1023.98px)'));
		expect(media.length).toBeGreaterThan(0);
		expect(media).toMatch(/\.fact-columns-groups {\s*grid-template-columns: minmax\(0, 1fr\);/);
	});
});
