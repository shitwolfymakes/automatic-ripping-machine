import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const css = readFileSync(resolve(__dirname, '../components/now-panel.css'), 'utf8');
const rule = (selector: string) => {
	const at = css.indexOf(`${selector} {`);
	expect(at, selector).toBeGreaterThan(-1);
	return css.slice(at).split('}')[0];
};

describe('now-panel.css', () => {
	it('is a tinted strip with a hairline between its items', () => {
		expect(rule('.now-panel')).toMatch(/background: var\(--color-primary-tint-1\);/);
		expect(rule('.now-panel-item + .now-panel-item')).toMatch(/border-left: 1px solid var\(--color-border\);/);
	});

	it('colours the Now value by the readout tone', () => {
		expect(rule(".now-panel[data-tone='warning'] .now-panel-value")).toMatch(
			/color: color-mix\(in srgb, var\(--color-status-waiting\)/
		);
		expect(rule(".now-panel[data-tone='error'] .now-panel-value")).toMatch(
			/color: color-mix\(in srgb, var\(--color-status-error\)/
		);
	});

	it('stacks the items below 1024px', () => {
		const media = css.slice(css.indexOf('@media (max-width: 1023.98px)'));
		expect(media).toMatch(/\.now-panel {\s*grid-template-columns: minmax\(0, 1fr\);/);
	});
});
