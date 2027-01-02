import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const read = (path: string) => readFileSync(resolve(__dirname, path), 'utf8');

// The job page's header card holds the facts panel built for the dashboard's review card. It reads one
// horizontal inset from its card, so it lines up with the title row.
describe('card inset', () => {
	it('the facts read --card-inset, keeping their own default', () => {
		expect(read('../components/fact-columns.css')).toContain('padding: 1rem var(--card-inset, 1rem) 0;');
	});

	it("the job page's header card sets it to the title row's inset", () => {
		const page = read('../../../routes/jobs/[id]/+page.svelte');
		const card = page.slice(page.indexOf('.job-detail-header-card {')).split('}')[0];
		expect(card).toMatch(/--card-inset: 1.25rem;/);
		expect(card).not.toMatch(/--card-notice/);
	});
});
