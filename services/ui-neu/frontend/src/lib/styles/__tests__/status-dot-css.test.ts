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
});
