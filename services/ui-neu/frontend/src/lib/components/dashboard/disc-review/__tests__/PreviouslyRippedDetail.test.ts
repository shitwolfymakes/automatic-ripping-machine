// Open arm the coverage tool reports that is Svelte's, not the component's:
// the date's `{formatDateTime(...)}` compiles to `(...) ?? ''`, and it is
// always a string.
import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import { formatDateTime } from '$lib/utils/format';
import type { PreviousRipView } from '$lib/types/api.gen';
import PreviouslyRippedDetail from '../PreviouslyRippedDetail.svelte';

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

function text(previous: PreviousRipView | null, loading = false): string {
	const { container } = renderComponent(PreviouslyRippedDetail, { props: { previous, loading } });
	return container.textContent?.replace(/\s+/g, ' ').trim() ?? '';
}

describe('PreviouslyRippedDetail', () => {
	afterEach(cleanup);

	it('names the earlier rip by its linked title and says its files are in the library', () => {
		expect(text(earlier())).toBe('Ripped as Resident Evil. Its files are still in the library.');
		expect(screen.getByRole('link', { name: 'Resident Evil' })).toHaveAttribute('href', '/jobs/job_old');
	});

	it.each([null, '   '])('calls an earlier rip titled %j an untitled disc', (title) => {
		text(earlier({ title }));
		expect(screen.getByRole('link')).toHaveTextContent('an untitled disc');
	});

	it('gives the date after "on" when ripped_at is set', () => {
		const at = '2026-10-12T06:35:00Z';
		expect(text(earlier({ ripped_at: at }))).toContain(`Resident Evil on ${formatDateTime(at)}.`);
	});

	it('ends the first sentence with ", partially." for a partial rip', () => {
		expect(text(earlier({ status: 'ripped_partial' }))).toContain('Resident Evil, partially.');
	});

	it.each([
		[false, 'Some of its files are no longer in the library.'],
		[null, 'It has no transcoded files.'],
		[undefined, 'It has no transcoded files.']
	])('says %s outputs_present as "%s"', (outputs_present, line) => {
		expect(text(earlier({ outputs_present } as Partial<PreviousRipView>))).toContain(line);
	});

	it('says the earlier job was deleted when there is no previous rip and loading is done', () => {
		expect(text(null, false)).toBe('Ripped before, but that job has since been deleted.');
	});

	it('says nothing while the first load is still running', () => {
		expect(text(null, true)).toBe('');
	});
});
