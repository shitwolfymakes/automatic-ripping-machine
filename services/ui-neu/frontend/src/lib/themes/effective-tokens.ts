/**
 * The token values a scheme shows in a mode: tokens.css's defaults under the
 * scheme's own entries, mirroring what `applyTokens` writes inline.
 */
import type { ColorScheme } from './builtin-schemes';
import { MODE_INVARIANT_ROLES } from './apply-scheme';

export type Mode = 'light' | 'dark';

export interface BaseTokens {
	/** The `@theme {}` and `:root {}` declarations. */
	light: Map<string, string>;
	/** The `.dark {}` declarations. */
	dark: Map<string, string>;
}

const DECLARATION = /^\s*(--[\w-]+)\s*:\s*([^;]+);/gm;

function declarations(block: string): Map<string, string> {
	return new Map([...block.matchAll(DECLARATION)].map((m) => [m[1], m[2].trim()]));
}

/** The text between a block's opening brace and the brace that closes it. */
function blockBody(css: string, opener: string): string {
	const start = css.indexOf(opener);
	if (start < 0) return '';
	const open = css.indexOf('{', start) + 1;
	let depth = 1;
	for (let i = open; i < css.length; i++) {
		if (css[i] === '{') depth++;
		else if (css[i] === '}' && --depth === 0) return css.slice(open, i);
	}
	return css.slice(open);
}

/** tokens.css's declarations by mode. */
export function parseTokensCss(css: string): BaseTokens {
	const light = new Map([...declarations(blockBody(css, '@theme')), ...declarations(blockBody(css, ':root {'))]);
	return { light, dark: declarations(blockBody(css, '.dark {')) };
}

/** The modes a scheme can show: both, or the one it locks. */
export function modesOf(scheme: ColorScheme): Mode[] {
	return scheme.mode ? [scheme.mode] : ['light', 'dark'];
}

/**
 * A lookup of the value `name` has under `scheme` in `mode`. In dark mode a
 * scheme's `-dark` twin wins, then its base value (applyTokens writes the base
 * inline when there is no twin), then tokens.css's dark block, then its light
 * block. `--color-primary` is mode-invariant: its `-dark` name is a legacy alias.
 */
export function effectiveTokens(
	scheme: ColorScheme,
	mode: Mode,
	base: BaseTokens
): (name: string) => string | undefined {
	return (name) => {
		const dark = mode === 'dark';
		const twin = dark && !MODE_INVARIANT_ROLES.has(name) ? scheme.tokens[`${name}-dark`] : undefined;
		return twin ?? scheme.tokens[name] ?? (dark ? base.dark.get(name) : undefined) ?? base.light.get(name);
	};
}
