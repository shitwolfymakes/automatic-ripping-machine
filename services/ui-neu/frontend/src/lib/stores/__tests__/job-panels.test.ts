import { describe, it, expect } from 'vitest';
import { JobPanels, visibleTabs } from '$lib/stores/job-panels.svelte';
import { createJob } from '$lib/__fixtures__/job';

describe('JobPanels', () => {
	it('starts on the Disc tab with the title search part and no initial search type', () => {
		const panels = new JobPanels();
		expect(panels.tab).toBe('disc');
		expect(panels.searchPart).toBe('title');
		expect(panels.titleInitialType).toBeUndefined();
	});

	it('show switches tabs without touching the search part', () => {
		const panels = new JobPanels();
		panels.openSearch('episodes');
		panels.show('log');
		expect(panels.tab).toBe('log');
		expect(panels.searchPart).toBe('episodes');
	});

	it('remembers the Log tab was shown, after another tab shows', () => {
		const panels = new JobPanels();
		expect(panels.logShown).toBe(false);
		panels.show('metadata');
		expect(panels.logShown).toBe(false);
		panels.show('log');
		panels.show('disc');
		expect(panels.logShown).toBe(true);
	});

	it('forgetLog keeps the Log panel only while the Log tab is showing', () => {
		const panels = new JobPanels();
		panels.show('log');
		panels.forgetLog();
		expect(panels.logShown).toBe(true);
		panels.show('disc');
		panels.forgetLog();
		expect(panels.logShown).toBe(false);
	});

	it('openSearch opens the Search tab on the given part', () => {
		const panels = new JobPanels();
		panels.openSearch('music');
		expect(panels.tab).toBe('search');
		expect(panels.searchPart).toBe('music');
	});

	it('openSearch on the title part clears the initial search type', () => {
		const panels = new JobPanels();
		panels.titleInitialType = 'tv';
		panels.openSearch('title');
		expect(panels.titleInitialType).toBeUndefined();
	});

	it('keeps the initial search type when another part opens', () => {
		const panels = new JobPanels();
		panels.titleInitialType = 'tv';
		panels.openSearch('episodes');
		expect(panels.titleInitialType).toBe('tv');
	});

	it('searchSeries opens the title part on the tv search type', () => {
		const panels = new JobPanels();
		panels.openSearch('episodes');
		panels.searchSeries();
		expect(panels.tab).toBe('search');
		expect(panels.searchPart).toBe('title');
		expect(panels.titleInitialType).toBe('tv');
	});
});

describe('visibleTabs', () => {
	it('all four for a film at review', () => {
		expect(visibleTabs(createJob({ status: 'awaiting_review', disc_type: 'bluray', media_type: 'movie' }))).toEqual([
			'disc',
			'search',
			'metadata',
			'log'
		]);
	});

	it('no search while ripping (can_resolve false)', () => {
		expect(visibleTabs(createJob({ status: 'ripping', disc_type: 'dvd' }))).toEqual(['disc', 'metadata', 'log']);
	});

	it('search back at ripped', () => {
		expect(visibleTabs(createJob({ status: 'ripped', disc_type: 'dvd' }))).toContain('search');
		expect(visibleTabs(createJob({ status: 'ripped_partial', disc_type: 'cd' }))).toContain('search');
	});

	it('search for a disc of unknown kind, like a video disc', () => {
		expect(visibleTabs(createJob({ status: 'awaiting_review', disc_type: 'unknown' }))).toContain('search');
	});

	it('no search for a data disc', () => {
		expect(visibleTabs(createJob({ status: 'awaiting_review', disc_type: 'data' }))).toEqual([
			'disc',
			'metadata',
			'log'
		]);
	});
});
