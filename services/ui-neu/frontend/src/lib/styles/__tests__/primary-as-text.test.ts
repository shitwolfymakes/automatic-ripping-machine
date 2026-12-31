import { describe, it, expect } from 'vitest';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';

// Primary-coloured text reads --color-primary-text, never --color-primary: the
// primary fill is mode-invariant and tuned for buttons (white text on it), so
// as text on a dark surface it falls under 3.5:1 in Okabe-Ito and in Default.
// --color-primary-text has a dark twin for exactly this use.
const src = resolve(__dirname, '../../..');
const PRIMARY_AS_TEXT = /(^|[^-])color:\s*var\(--color-primary\)/;

function styleFiles(dir: string): string[] {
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

describe('primary as text', () => {
	it('flags a rule that prints text in the primary fill colour', () => {
		expect(PRIMARY_AS_TEXT.test('.x { color: var(--color-primary); }')).toBe(true);
		expect(PRIMARY_AS_TEXT.test('.x { color: var(--color-primary-text); }')).toBe(false);
		expect(PRIMARY_AS_TEXT.test('.x { border-color: var(--color-primary); }')).toBe(false);
	});

	it('reads --color-primary-text in every component and block', () => {
		const offenders = styleFiles(src)
			.filter((path) => PRIMARY_AS_TEXT.test(readFileSync(path, 'utf8')))
			.map((path) => relative(src, path));
		expect(offenders, 'rules printing text in --color-primary').toEqual([]);
	});
});
