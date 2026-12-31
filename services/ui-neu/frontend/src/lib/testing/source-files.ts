/**
 * Helpers for the repo-wide style scans: the style files under a root and
 * the rules inside a stylesheet.
 */
import { readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';

/** Every `.css` and `.svelte` file under `dir`, skipping `__tests__` folders. */
export function styleFiles(dir: string): string[] {
	const out: string[] = [];
	for (const name of readdirSync(dir)) {
		const path = join(dir, name);
		if (statSync(path).isDirectory()) {
			if (name !== '__tests__') out.push(...styleFiles(path));
		} else if (/\.(css|svelte)$/.test(name)) {
			out.push(path);
		}
	}
	return out;
}

export interface RuleBlock {
	selector: string;
	body: string;
}

/** Each innermost rule of a stylesheet (the ones with declarations), with its selector. */
export function ruleBlocks(css: string): RuleBlock[] {
	return [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((m) => {
		// the text before the brace may carry an enclosing at-rule's header above a blank line,
		// and comments
		const parts = m[1].replace(/\/\*[\s\S]*?\*\//g, '').split(/\n\s*\n/);
		return { selector: parts[parts.length - 1].trim(), body: m[2] };
	});
}
