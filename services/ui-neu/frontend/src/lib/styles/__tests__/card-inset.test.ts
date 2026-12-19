import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const read = (path: string) => readFileSync(resolve(__dirname, path), 'utf8');

// The job page's header card holds blocks built for the dashboard's review card (status bar, previously-ripped
// notice) and the facts panel. Each reads one horizontal inset from its card, so they line up with the title row.
describe('card inset', () => {
	it('the status bar, the notice and the facts read --card-inset, keeping their own default', () => {
		expect(read('../../components/dashboard/disc-review/DiscReviewStatusBar.svelte')).toContain(
			'padding: 0.375rem var(--card-inset, 1rem);'
		);
		expect(read('../../components/dashboard/disc-review/PreviouslyRippedNotice.svelte')).toContain(
			'margin: var(--card-notice-top, 0) var(--card-inset, 1rem) var(--card-notice-bottom, 0.75rem);'
		);
		expect(read('../components/fact-columns.css')).toContain('padding: 1rem var(--card-inset, 1rem) 0;');
	});

	it("the job page's header card sets them to the title row's inset, with even gaps around the notice", () => {
		const page = read('../../../routes/jobs/[id]/+page.svelte');
		const card = page.slice(page.indexOf('.job-detail-header-card {')).split('}')[0];
		expect(card).toMatch(/--card-inset: 1.25rem;/);
		expect(card).toMatch(/--card-notice-top: 0.75rem;/);
		expect(card).toMatch(/--card-notice-bottom: 0;/);
	});
});
