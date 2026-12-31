import { describe, it, expect } from 'vitest';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';

// Text on a solid tone fill reads that fill's own on-colour: --color-on-<tone>
// on a tone fill, --color-on-status on a status fill, --color-on-status-deep
// on a deep shade. In Default white passes on red-600 but not on amber-500
// or green-600, so the on-colour differs per tone; a scheme whose fills are
// all bright sets --color-on-tone and the four tone on-colours follow it.
const src = resolve(__dirname, '../../..');
const TONE_FILL =
	/background(?:-color)?:\s*var\(--color-(danger|warning|success|info|status-deep-[a-z-]+|status-[a-z-]+)\)/;
const TEXT_TOKEN = /(?:^|[^-])color:\s*var\(--color-([\w-]+)\)/;

/** The on-colour a fill's text must read. */
export function onColourFor(fill: string): string {
	if (fill.startsWith('status-deep-')) return 'on-status-deep';
	if (fill.startsWith('status-')) return 'on-status';
	return `on-${fill}`;
}

function styleFiles(dir: string): string[] {
	const out: string[] = [];
	for (const name of readdirSync(dir)) {
		const path = join(dir, name);
		if (name === '__tests__') continue;
		if (statSync(path).isDirectory()) out.push(...styleFiles(path));
		else if (/\.(svelte|css)$/.test(name)) out.push(path);
	}
	return out;
}

function ruleBlocks(text: string): string[] {
	return text.split('}').map((block) => block.slice(block.lastIndexOf('{') + 1));
}

/** `fill -> text` for every block that sets a tone fill and a text colour that is not the fill's on-colour. */
export function mispairedBlocks(text: string): string[] {
	const out: string[] = [];
	for (const block of ruleBlocks(text)) {
		const fill = TONE_FILL.exec(block);
		const colour = TEXT_TOKEN.exec(block);
		if (fill && colour && colour[1] !== onColourFor(fill[1])) out.push(`${fill[1]} -> ${colour[1]}`);
	}
	return out;
}

describe('text on a solid tone fill', () => {
	it.each([
		['danger', 'on-danger'],
		['warning', 'on-warning'],
		['status-error', 'on-status'],
		['status-deep-active', 'on-status-deep']
	])('%s wants %s', (fill, on) => {
		expect(onColourFor(fill)).toBe(on);
	});

	it('flags a tone fill under any other text token, and passes the matching one or no text rule', () => {
		expect(mispairedBlocks('.x { background: var(--color-status-error); color: var(--color-on-primary); }')).toEqual([
			'status-error -> on-primary'
		]);
		expect(mispairedBlocks('.x { background: var(--color-warning); color: var(--color-on-tone); }')).toEqual([
			'warning -> on-tone'
		]);
		expect(mispairedBlocks('.x { background: var(--color-success); color: var(--color-on-success); }')).toEqual([]);
		expect(mispairedBlocks('.x { background: var(--color-success); border-color: var(--color-text); }')).toEqual([]);
	});

	it('pairs every tone fill with its own on-colour in every component and block', () => {
		const offenders = styleFiles(src).flatMap((path) =>
			mispairedBlocks(readFileSync(path, 'utf8')).map((pair) => `${relative(src, path)}: ${pair}`)
		);
		expect(offenders, 'tone fills under the wrong text token').toEqual([]);
	});
});
