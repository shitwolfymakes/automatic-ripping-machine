import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const css = readFileSync(resolve(__dirname, '../components/status-dot.css'), 'utf8');

describe('status-dot colours', () => {
	it('warn, warning and waiting dots take --color-status-waiting, the badge colour for the same states', () => {
		const at = css.indexOf("[data-status='warn']");
		expect(at).toBeGreaterThan(-1);
		expect(css.slice(at).split('}')[0]).toMatch(/background: var\(--color-status-waiting\);/);
		expect(css).not.toContain('var(--color-warning)');
	});

	it('carries the shape edge, so a bright dot reaches 3:1 on a light card', () => {
		const at = css.indexOf('.status-dot {');
		expect(at).toBeGreaterThan(-1);
		expect(css.slice(at).split('}')[0]).toMatch(/box-shadow: 0 0 0 1px var\(--shape-edge\);/);
	});
});
