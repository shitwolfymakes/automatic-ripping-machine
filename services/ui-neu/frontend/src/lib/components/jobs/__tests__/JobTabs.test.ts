import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup } from '$lib/testing/render';
import JobTabs from '../JobTabs.svelte';
import { createJob } from '$lib/__fixtures__/job';
import { JobPanels } from '$lib/stores/job-panels.svelte';
import type { JobView } from '$lib/types/api.gen';

function render(fields: Partial<JobView>, panels = new JobPanels()) {
	const view = renderComponent(JobTabs, { job: createJob({ disc_type: 'dvd', ...fields }), panels });
	return { panels, view };
}

const tabNames = () => screen.getAllByRole('tab').map((t) => t.textContent?.trim());
const selected = () => screen.getByRole('tab', { selected: true }).textContent?.trim();

describe('JobTabs', () => {
	afterEach(() => cleanup());

	it('renders the visible tabs as a tablist with Disc selected', () => {
		render({ status: 'awaiting_review' });
		expect(screen.getByRole('tablist')).toBeInTheDocument();
		expect(tabNames()).toEqual(['Disc', 'Search', 'Metadata', 'Log']);
		expect(selected()).toBe('Disc');
	});

	it('switches tab on click', async () => {
		const { panels } = render({ status: 'awaiting_review' });
		await fireEvent.click(screen.getByRole('tab', { name: 'Log' }));
		expect(panels.tab).toBe('log');
		expect(selected()).toBe('Log');
		expect(screen.getByRole('tab', { name: 'Disc' })).toHaveAttribute('aria-selected', 'false');
	});

	it('falls back to Disc when the active Search tab is hidden', () => {
		const panels = new JobPanels();
		panels.openSearch('title');
		render({ status: 'ripping' }, panels);
		expect(tabNames()).toEqual(['Disc', 'Metadata', 'Log']);
		expect(selected()).toBe('Disc');
	});
});
