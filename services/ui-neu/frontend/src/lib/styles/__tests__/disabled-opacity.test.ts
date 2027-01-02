import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { relative, resolve } from 'node:path';
import { ruleBlocks, styleFiles } from '$lib/testing/source-files';

// A disabled control is never faded. At 40% opacity its label read 1.9:1;
// the look is a quiet fill (--color-disabled-fill), a muted label and the
// hatched band (--disabled-band), from the block that owns the control.
const src = resolve(__dirname, '../../..');
const DISABLED = /:disabled|\[data-disabled|\[aria-disabled/;

/** The selectors of rules that fade a disabled state. */
export function fadedDisabledRules(css: string): string[] {
	return ruleBlocks(css)
		.filter(({ selector, body }) => DISABLED.test(selector) && /(^|[^-])opacity\s*:/.test(body))
		.map(({ selector }) => selector);
}

describe('disabled controls are never faded', () => {
	it('flags opacity in a :disabled, [data-disabled] or [aria-disabled] rule and nothing else', () => {
		expect(fadedDisabledRules('.a:disabled { opacity: 0.4; } .b[data-disabled="true"] { opacity: 0.5; }')).toEqual([
			'.a:disabled',
			'.b[data-disabled="true"]'
		]);
		expect(fadedDisabledRules(".c[aria-disabled='true'] { opacity: 0.5; }")).toEqual([".c[aria-disabled='true']"]);
		expect(fadedDisabledRules('.a:disabled { color: red; } .b { opacity: 0.5; } .x { --my-opacity: 1; }')).toEqual([]);
	});

	it('no block or component fades a disabled state', () => {
		const offenders = styleFiles(src).flatMap((path) =>
			fadedDisabledRules(readFileSync(path, 'utf8')).map((selector) => `${relative(src, path)}: ${selector}`)
		);
		expect(offenders).toEqual([]);
	});
});
