import { describe, it, expect } from 'vitest';
import { mkdtempSync, mkdirSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, relative } from 'node:path';
import { ruleBlocks, styleFiles } from '../source-files';

describe('styleFiles', () => {
	it('lists every .css and .svelte file under a root, skipping __tests__ folders and other files', () => {
		const root = mkdtempSync(join(tmpdir(), 'source-files-'));
		try {
			mkdirSync(join(root, 'a/__tests__'), { recursive: true });
			mkdirSync(join(root, 'b'));
			writeFileSync(join(root, 'a/one.css'), '');
			writeFileSync(join(root, 'a/Two.svelte'), '');
			writeFileSync(join(root, 'a/three.ts'), '');
			writeFileSync(join(root, 'a/__tests__/four.css'), '');
			writeFileSync(join(root, 'b/five.svelte'), '');
			expect(
				styleFiles(root)
					.map((p) => relative(root, p))
					.sort()
			).toEqual(['a/Two.svelte', 'a/one.css', 'b/five.svelte']);
		} finally {
			rmSync(root, { recursive: true, force: true });
		}
	});
});

describe('ruleBlocks', () => {
	it('yields each innermost rule with its selector and declarations, through nested at-rules', () => {
		const css = `
@layer components {
	.a { color: red; }
	@media (min-width: 1px) {
		.b:disabled, .c { opacity: 0.5; }
	}
}`;
		expect(ruleBlocks(css)).toEqual([
			{ selector: '.a', body: ' color: red; ' },
			{ selector: '.b:disabled, .c', body: ' opacity: 0.5; ' }
		]);
	});

	it('leaves a comment before the selector out of it', () => {
		const css = `/* the header */
.a { color: red; }
/* why .b looks
   the way it does */
.b { color: red; }`;
		expect(ruleBlocks(css).map((r) => r.selector)).toEqual(['.a', '.b']);
	});
});
