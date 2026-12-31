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
	it('the fill carries the shape edge inset, so an empty fill draws nothing and the track may clip', () => {
		expect(rule('.progress-fill')).toMatch(/box-shadow: inset 0 0 0 1px var\(--shape-edge\);/);
	});

	it('the track clips, keeping stacked segments and the indeterminate sweep inside its corners', () => {
		expect(rule('.progress-track')).toMatch(/overflow: hidden;/);
		expect(css).not.toMatch(/\.progress-track\[data-indeterminate='true'\] \{/);
	});
});
