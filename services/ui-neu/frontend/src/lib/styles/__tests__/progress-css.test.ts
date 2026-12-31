import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const css = readFileSync(resolve(__dirname, '../components/progress.css'), 'utf8');
const rule = (selector: string) => {
	const at = css.indexOf(`${selector} {`);
	expect(at, selector).toBeGreaterThan(-1);
	return css.slice(at).split('}')[0];
};

describe('progress', () => {
	it('the fill carries the shape edge', () => {
		expect(rule('.progress-fill')).toMatch(/box-shadow: var\(--shape-edge\);/);
	});

	it('the track clips only while indeterminate, so the edge is not cut top and bottom', () => {
		expect(rule('.progress-track')).not.toMatch(/overflow/);
		expect(rule(".progress-track[data-indeterminate='true']")).toMatch(/overflow: hidden;/);
	});
});
