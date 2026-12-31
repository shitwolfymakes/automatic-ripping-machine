import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { ruleBlocks } from '$lib/testing/source-files';

// The log terminal's text reads the terminal roles (tokens.css), never a mix of the ink with
// transparent or of a tone with the ink: in light mode the ink is dark, so such a mix falls under
// the contrast floor. Fills, rules and borders may still mix.
const components = resolve(__dirname, '../../components');
const PANEL_FILES = [
	'logs/LogView.svelte',
	'logs/log-view/LogSearchField.svelte',
	'logs/log-view/LogSegmentGroup.svelte',
	'jobs/JobLogPanel.svelte',
	'jobs/JobRawMetadata.svelte',
	'shared/JsonTree.svelte'
];
const INK_MIX = /color-mix\(in srgb, var\(--color-terminal-ink\) \d+%, transparent\)/;
const TONE_WITH_INK = /color-mix\(in srgb, var\(--color-[\w-]+\) \d+%, var\(--color-terminal-ink\)\)/;

function textColours(file: string): { selector: string; value: string }[] {
	const source = readFileSync(resolve(components, file), 'utf8');
	const style = source.slice(source.indexOf('<style>'), source.indexOf('</style>'));
	return ruleBlocks(style).flatMap((rule) =>
		[...rule.body.matchAll(/(?:^|\s)color:\s*([^;]+);/g)].map((m) => ({ selector: rule.selector, value: m[1].trim() }))
	);
}

describe('terminal text roles', () => {
	it.each(PANEL_FILES)('%s paints no text with an ink or tone mix', (file) => {
		const offenders = textColours(file).filter(({ value }) => INK_MIX.test(value) || TONE_WITH_INK.test(value));
		expect(offenders).toEqual([]);
	});

	it('the log view reads the terminal roles for its lines, times, counters and messages', () => {
		const colours = Object.fromEntries(textColours('logs/LogView.svelte').map((c) => [c.selector, c.value]));
		expect(colours['.log-view-line']).toBe('var(--color-terminal-ink)');
		expect(colours['.log-view-time']).toBe('var(--color-terminal-dim)');
		expect(colours['.log-view-count']).toBe('var(--color-terminal-dim)');
		expect(colours['.log-view-message']).toBe('var(--color-terminal-dim)');
		expect(colours[".log-view-message[data-tone='error']"]).toBe('var(--color-terminal-danger)');
		expect(colours[".log-view-line[data-tone='debug']"]).toBe('var(--color-terminal-dim)');
		expect(colours[".log-view-line[data-tone='warning']"]).toBe('var(--color-terminal-warning)');
		expect(colours[".log-view-line[data-tone='danger']"]).toBe('var(--color-terminal-danger)');
		expect(colours['.log-view-pill']).toBe('var(--color-terminal-link)');
		expect(colours['.log-view-titlebar :global(.btn-link)']).toBe('var(--color-terminal-link)');
	});

	it('the search field reads the placeholder role for its prompt and placeholder, dim for its count', () => {
		const colours = Object.fromEntries(
			textColours('logs/log-view/LogSearchField.svelte').map((c) => [c.selector, c.value])
		);
		expect(colours['.log-view-search :global(.log-view-search-prompt)']).toBe('var(--color-terminal-placeholder)');
		expect(colours['.log-view-search input::placeholder']).toBe('var(--color-terminal-placeholder)');
		expect(colours['.log-view-search-count']).toBe('var(--color-terminal-dim)');
	});

	it('a chosen segment reads the selection pair, an unchosen one the dim role', () => {
		const colours = Object.fromEntries(
			textColours('logs/log-view/LogSegmentGroup.svelte').map((c) => [c.selector, c.value])
		);
		expect(colours['.log-view-segment']).toBe('var(--color-terminal-dim)');
		expect(colours['.log-view-segment-label']).toBe('var(--color-terminal-dim)');
		expect(colours[".log-view-segment[aria-checked='true']"]).toBe('var(--color-on-terminal-selected)');
	});

	it('the job log panel reads dim for its count and success for its live mark', () => {
		const colours = Object.fromEntries(textColours('jobs/JobLogPanel.svelte').map((c) => [c.selector, c.value]));
		expect(colours['.job-log-panel-count']).toBe('var(--color-terminal-dim)');
		expect(colours['.job-log-panel-live']).toBe('var(--color-terminal-success)');
	});
});
