import { describe, it, expect, afterEach } from 'vitest';
import { tick } from 'svelte';
import { renderComponent, screen, fireEvent, cleanup } from '$lib/testing/render';
import JobTabs from '../JobTabs.svelte';
import { createJob } from '$lib/__fixtures__/job';
import { JOB_TABPANEL_ID, JobPanels, jobTabId } from '$lib/stores/job-panels.svelte';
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
		expect(tabNames()).toEqual(['Disc', 'Title', 'Metadata', 'Log']);
		expect(selected()).toBe('Disc');
	});

	it('adds the Episodes tab after Title for a TV job', () => {
		render({ status: 'awaiting_review', media_type: 'tv' });
		expect(tabNames()).toEqual(['Disc', 'Title', 'Episodes', 'Metadata', 'Log']);
		expect(screen.getByRole('tab', { name: 'Episodes' })).toHaveAttribute('id', jobTabId('episodes'));
	});

	it('switches tab on click', async () => {
		const { panels } = render({ status: 'awaiting_review' });
		await fireEvent.click(screen.getByRole('tab', { name: 'Log' }));
		expect(panels.tab).toBe('log');
		expect(selected()).toBe('Log');
		expect(screen.getByRole('tab', { name: 'Disc' })).toHaveAttribute('aria-selected', 'false');
	});

	it('ties each tab to the job tab panel', () => {
		render({ status: 'awaiting_review' });
		const tabs = screen.getAllByRole('tab');
		expect(new Set(tabs.map((t) => t.id)).size).toBe(4);
		for (const t of tabs) expect(t).toHaveAttribute('aria-controls', JOB_TABPANEL_ID);
		expect(screen.getByRole('tab', { name: 'Disc' })).toHaveAttribute('id', jobTabId('disc'));
	});

	it('moves between tabs with the arrow keys', async () => {
		const { panels } = render({ status: 'awaiting_review' });
		const disc = screen.getByRole('tab', { name: 'Disc' });
		expect(disc).toHaveAttribute('tabindex', '0');
		expect(screen.getByRole('tab', { name: 'Title' })).toHaveAttribute('tabindex', '-1');
		await fireEvent.keyDown(disc, { key: 'ArrowRight' });
		expect(panels.tab).toBe('title');
		expect(document.activeElement).toBe(screen.getByRole('tab', { name: 'Title' }));
		await fireEvent.keyDown(document.activeElement!, { key: 'ArrowLeft' });
		await fireEvent.keyDown(document.activeElement!, { key: 'ArrowLeft' });
		expect(panels.tab).toBe('log');
	});

	it('leaves the tab and the key alone for any other key', async () => {
		const { panels } = render({ status: 'awaiting_review' });
		const disc = screen.getByRole('tab', { name: 'Disc' });
		disc.focus();
		// fireEvent answers false when the handler called preventDefault.
		expect(await fireEvent.keyDown(disc, { key: 'Enter' })).toBe(true);
		expect(panels.tab).toBe('disc');
		expect(document.activeElement).toBe(disc);
		expect(await fireEvent.keyDown(disc, { key: 'ArrowRight' })).toBe(false);
	});

	it('steps through Title and Episodes with the arrow keys on a TV job', async () => {
		const { panels } = render({ status: 'awaiting_review', media_type: 'tv' });
		await fireEvent.keyDown(screen.getByRole('tab', { name: 'Disc' }), { key: 'ArrowRight' });
		await fireEvent.keyDown(document.activeElement!, { key: 'ArrowRight' });
		expect(panels.tab).toBe('episodes');
		expect(document.activeElement).toBe(screen.getByRole('tab', { name: 'Episodes' }));
		await fireEvent.keyDown(document.activeElement!, { key: 'ArrowRight' });
		expect(panels.tab).toBe('metadata');
	});

	it('draws folder tabs with a hidden icon per tab', () => {
		render({ status: 'awaiting_review', media_type: 'tv' });
		const list = screen.getByRole('tablist');
		expect(list).toHaveClass('tabs', 'tabs-folder');
		for (const tab of screen.getAllByRole('tab')) {
			expect(tab).toHaveClass('tabs-tab');
			expect(tab.querySelectorAll('svg[aria-hidden="true"]')).toHaveLength(1);
		}
		for (const name of ['Disc', 'Title', 'Episodes', 'Metadata', 'Log'])
			expect(screen.getByRole('tab', { name })).toBeInTheDocument();
	});

	it('draws the Disc, Metadata and Log tabs with the icons the job editor design names', () => {
		render({ status: 'awaiting_review', media_type: 'tv' });
		for (const [name, icon] of [
			['Disc', 'disc'],
			['Metadata', 'metadata'],
			['Log', 'terminal']
		]) {
			expect(screen.getByRole('tab', { name }).querySelector('svg')).toHaveAttribute('data-icon', icon);
		}
	});

	it('ArrowRight still moves focus with icons in the tabs', async () => {
		const { panels } = render({ status: 'awaiting_review' });
		await fireEvent.keyDown(screen.getByRole('tab', { name: 'Disc' }), { key: 'ArrowRight' });
		expect(panels.tab).toBe('title');
		expect(document.activeElement).toBe(screen.getByRole('tab', { name: 'Title' }));
		expect(selected()).toBe('Title');
	});

	it('falls back to Disc when the active Title tab is hidden, and drops the hidden tab from the panels', async () => {
		const panels = new JobPanels();
		panels.openSearch('title');
		render({ status: 'ripping' }, panels);
		expect(tabNames()).toEqual(['Disc', 'Metadata', 'Log']);
		expect(selected()).toBe('Disc');
		// The Title tab must not reopen by itself when it is offered again.
		await tick();
		expect(panels.tab).toBe('disc');
	});

	it('falls back to Disc when the active Episodes tab is hidden on a film', () => {
		const panels = new JobPanels();
		panels.openSearch('episodes');
		render({ status: 'awaiting_review', media_type: 'movie' }, panels);
		expect(tabNames()).toEqual(['Disc', 'Title', 'Metadata', 'Log']);
		expect(selected()).toBe('Disc');
	});
});
