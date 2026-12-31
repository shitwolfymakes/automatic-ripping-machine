import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const css = readFileSync(resolve(__dirname, '../components/stat.css'), 'utf8');

describe('stat.css', () => {
	it('has a processing modifier that colours the value in the transcoding status', () => {
		const at = css.indexOf('.stat-processing .stat-value {');
		expect(at).toBeGreaterThan(-1);
		expect(css.slice(at, css.indexOf('}', at))).toMatch(/color: var\(--color-status-transcoding\);/);
	});

	it('prints the default value in primary text, not the primary fill', () => {
		const at = css.indexOf('.stat-value {');
		expect(css.slice(at, css.indexOf('}', at))).toMatch(/color: var\(--color-primary-text\);/);
	});
});
