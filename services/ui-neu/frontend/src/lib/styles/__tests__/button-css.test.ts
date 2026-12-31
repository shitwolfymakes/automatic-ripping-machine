import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { ruleBlocks } from '$lib/testing/source-files';

const css = readFileSync(resolve(__dirname, '../components/button.css'), 'utf8');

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
