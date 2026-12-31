import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import type { PreviousRipView } from '$lib/types/api.gen';
import PreviouslyRippedNotice from '../PreviouslyRippedNotice.svelte';

function earlier(overrides: Partial<PreviousRipView> = {}): PreviousRipView {
	return {
		job_id: 'job_old',
		title: 'Resident Evil',
		year: 2012,
		status: 'ripped',
		ripped_at: null,
		outputs_present: true,
		...overrides
	} as PreviousRipView;
}

function renderNotice(previous: PreviousRipView | null, loading = false) {
	renderComponent(PreviouslyRippedNotice, { props: { previous, loading } });
	return screen.getByTestId('previously-ripped');
}

// The notice is the dashboard card's box around PreviouslyRippedDetail, which carries the wording.
describe('PreviouslyRippedNotice', () => {
	afterEach(cleanup);

	it('boxes the detail line: the linked earlier rip and where its files are', () => {
		const notice = renderNotice(earlier());
		expect(screen.getByRole('link', { name: 'Resident Evil' })).toHaveAttribute('href', '/jobs/job_old');
		expect(notice).toHaveTextContent('Ripped as Resident Evil. Its files are still in the library.');
	});

	it('says the earlier job was deleted when there is no previous rip and loading is done', () => {
		expect(renderNotice(null, false)).toHaveTextContent('Ripped before, but that job has since been deleted.');
	});

	it('stays empty while the first load is still running', () => {
		expect(renderNotice(null, true).textContent?.trim()).toBe('');
	});
});
