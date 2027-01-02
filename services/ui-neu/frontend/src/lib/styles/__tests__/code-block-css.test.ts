import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const css = readFileSync(resolve(__dirname, '../components/code-block.css'), 'utf8');
const rule = (selector: string) => {
	const at = css.indexOf(`${selector} {`);
	expect(at, selector).toBeGreaterThan(-1);
	return css.slice(at).split('}')[0];
};

describe('code-block terminal', () => {
	it('paints the well and its text from the terminal roles, so it follows the mode', () => {
		const terminal = rule('.code-block-terminal');
		expect(terminal).toContain('background: var(--color-terminal-bg);');
		expect(terminal).toContain('color: var(--color-terminal-ink);');
	});

	it('sets the syntax colours from the terminal roles: link for keys, success for strings, warning for numbers, dim for punctuation', () => {
		const terminal = rule('.code-block-terminal');
		expect(terminal).toContain('--code-key: var(--color-terminal-link);');
		expect(terminal).toContain('--code-string: var(--color-terminal-success);');
		expect(terminal).toContain('--code-number: var(--color-terminal-warning);');
		expect(terminal).toContain('--code-punct: var(--color-terminal-dim);');
		for (const line of terminal.split('\n').filter((l) => l.includes('--code-'))) expect(line).not.toMatch(/color-mix/);
	});

	it('carries the log frame edge, primary at 30 percent, so the light panel keeps a boundary on a card', () => {
		expect(rule('.code-block-terminal')).toContain(
			'border-color: color-mix(in srgb, var(--color-primary) 30%, transparent);'
		);
	});

	it('describes the well as mode-aware in its header', () => {
		const header = css.slice(0, css.indexOf('@layer'));
		expect(header).not.toMatch(/same in both modes/);
		expect(header).toMatch(/terminal roles/);
	});
});
