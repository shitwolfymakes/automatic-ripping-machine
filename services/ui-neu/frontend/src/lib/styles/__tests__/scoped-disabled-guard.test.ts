/**
 * Svelte scoped styles compile unlayered, so they beat the blocks' `@layer components`
 * rules whatever the specificity. A scoped rule that paints a `.btn` or `.toggle` (its
 * fill, text, border, padding, filter or shadow) would therefore paint it disabled too,
 * and the shared disabled look (button.css, toggle.css) would never show. Such a rule
 * steps aside with `:not(:disabled)`, or is itself a disabled rule.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { relative, resolve } from 'node:path';
import { ruleBlocks, styleFiles } from '$lib/testing/source-files';

const CONTROL_CLASSES = new Set(['btn', 'toggle']);
const PAINT = /\b(background|color|border|filter|box-shadow)/;
/* padding matters only where the hatched band needs its 22px: never on an icon or link button */
const PAINT_WITH_PADDING = /\b(background|color|border|padding|filter|box-shadow)/;
const BANDLESS = /\b(btn-icon|btn-link)\b/;

/** The scoped class names that sit on an element alongside `btn` or `toggle`. */
export function controlClasses(source: string): Set<string> {
	const out = new Set<string>();
	for (const tag of source.matchAll(/<(?:button|a|input|span|div)\b[^>]*>/g)) {
		const classAttr = /\sclass=(?:"([^"]*)"|\{`([^`]*)`\})/.exec(tag[0]);
		const words = new Set((classAttr?.[1] ?? classAttr?.[2] ?? '').match(/[a-z][a-z0-9-]*/g) ?? []);
		if (![...CONTROL_CLASSES].some((c) => words.has(c))) continue;
		for (const w of words) out.add(w);
		for (const d of tag[0].matchAll(/\sclass:([a-z][a-z0-9-]*)/g)) out.add(d[1]);
	}
	for (const c of CONTROL_CLASSES) out.delete(c);
	return out;
}

/** Scoped rules that paint a control's own class without yielding to :disabled. */
export function unguardedControlRules(source: string): string[] {
	const style = /<style[^>]*>([\s\S]*?)<\/style>/.exec(source)?.[1] ?? '';
	const classes = controlClasses(source);
	const paint = BANDLESS.test(source) ? PAINT : PAINT_WITH_PADDING;
	return ruleBlocks(style)
		.filter(({ selector, body }) => {
			if (/disabled/.test(selector) || !paint.test(body)) return false;
			return [...classes].some((c) => new RegExp(`\\.${c}(?![a-z0-9-])`).test(selector));
		})
		.map(({ selector }) => selector);
}

describe('scoped styles on buttons and toggles yield to the disabled look', () => {
	it('every scoped rule that paints a .btn or .toggle carries :not(:disabled) or is a disabled rule', () => {
		const root = resolve(__dirname, '../../..');
		const offenders: string[] = [];
		for (const file of styleFiles(root).filter((f) => f.endsWith('.svelte'))) {
			for (const selector of unguardedControlRules(readFileSync(file, 'utf8'))) {
				offenders.push(`${relative(root, file)}: ${selector}`);
			}
		}
		expect(offenders).toEqual([]);
	});
});
