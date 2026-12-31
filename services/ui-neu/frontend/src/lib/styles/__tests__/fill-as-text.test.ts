import { describe, it, expect } from 'vitest';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';

// Fill tokens never print text. --color-primary, the four tones and the four
// accents are fills, bars and borders: mode-invariant or tuned for black or
// white text on them, so as text on a surface they fall under 3.5:1 in one
// mode or the other. Text reads the matching text role instead:
// --color-primary-text, --color-<tone>-text, or a text role for the accents.
const src = resolve(__dirname, '../../..');
const FILL_AS_TEXT = /(^|[^-])color:\s*var\(--color-(primary|danger|warning|success|info|accent-[1-4])\)/;

// The file icon's category colours are glyphs, not text, and stay on the
// accents; their contrast as small shapes is an open question of the scheme.
const GLYPH_COLOUR_FILES = new Set(['lib/components/files/FileIcon.svelte']);
const ACCENT_AS_TEXT = /(^|[^-])color:\s*var\(--color-accent-[1-4]\)/;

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

function offends(path: string): boolean {
	const text = readFileSync(path, 'utf8');
	if (GLYPH_COLOUR_FILES.has(relative(src, path))) {
		return FILL_AS_TEXT.test(text.replaceAll(new RegExp(ACCENT_AS_TEXT.source, 'g'), ''));
	}
	return FILL_AS_TEXT.test(text);
}

describe('fill as text', () => {
	it('flags a rule that prints text in a fill colour', () => {
		expect(FILL_AS_TEXT.test('.x { color: var(--color-primary); }')).toBe(true);
		expect(FILL_AS_TEXT.test('.x { color: var(--color-danger); }')).toBe(true);
		expect(FILL_AS_TEXT.test('.x { color: var(--color-accent-3); }')).toBe(true);
		expect(FILL_AS_TEXT.test('.x { color: var(--color-primary-text); }')).toBe(false);
		expect(FILL_AS_TEXT.test('.x { color: var(--color-danger-text); }')).toBe(false);
		expect(FILL_AS_TEXT.test('.x { border-color: var(--color-danger); }')).toBe(false);
		expect(FILL_AS_TEXT.test('.x { color: var(--color-on-danger-soft); }')).toBe(false);
	});

	it('lets the file icon colour its glyphs from the accents and nothing else', () => {
		expect(offends(resolve(src, 'lib/components/files/FileIcon.svelte'))).toBe(false);
	});

	it('reads a text role in every component and block', () => {
		const offenders = styleFiles(src)
			.filter((path) => offends(path))
			.map((path) => relative(src, path));
		expect(offenders, 'rules printing text in a fill colour').toEqual([]);
	});
});
