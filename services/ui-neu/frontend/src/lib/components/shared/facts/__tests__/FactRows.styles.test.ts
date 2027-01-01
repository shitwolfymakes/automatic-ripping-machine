import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const read = (path: string) => readFileSync(resolve(__dirname, path), 'utf8');

// The value-cell rules are :global, so they reach into child components; the
// ellipsis must stay on the text parts and leave component roots alone.
describe('FactRows styles', () => {
	const css = read('../FactRows.svelte').split('<style>')[1];

	it('ellipsizes only the text parts of a value, never every child', () => {
		expect(css).not.toMatch(/dd\s*>\s*\*/);
		expect(css).toContain(':global(.disc-review-widget-row > dd > :is(span, a, button))');
	});

	it('keeps the job page actions in the facts at their size', () => {
		const facts = read('../../../jobs/JobReviewFacts.svelte');
		for (const label of ['Search again', 'Change']) {
			const button = facts.slice(0, facts.indexOf(label)).split('<button').pop();
			expect(button, label).toContain('shrink-0');
		}
	});
});
