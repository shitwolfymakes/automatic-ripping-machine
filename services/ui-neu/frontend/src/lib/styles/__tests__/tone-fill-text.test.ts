import { describe, it, expect } from 'vitest';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';

// Text on a solid tone fill reads --color-on-tone, never --color-on-primary:
// a scheme whose tone fills are bright (Okabe-Ito's dark mode) sets on-tone
// dark while on-primary stays white, and white fails on those fills.
const src = resolve(__dirname, '../../..');
const TONE_FILL = /background(?:-color)?:\s*var\(--color-(?:danger|warning|success|info)\)/;
const ON_PRIMARY = /color:\s*var\(--color-on-primary\)/;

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

function pairsToneFillWithOnPrimary(path: string): boolean {
	return ruleBlocks(readFileSync(path, 'utf8')).some((block) => TONE_FILL.test(block) && ON_PRIMARY.test(block));
}

describe('text on a solid tone fill', () => {
	it('reads --color-on-tone in every component and block', () => {
		const offenders = styleFiles(src)
			.filter(pairsToneFillWithOnPrimary)
			.map((path) => relative(src, path));
		expect(offenders, 'rules pairing a tone fill with --color-on-primary').toEqual([]);
	});
});
