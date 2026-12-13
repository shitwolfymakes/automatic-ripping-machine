import { describe, it, expect } from 'vitest';
import { JobPanels, visibleTabs } from '$lib/stores/job-panels.svelte';
import { createJob } from '$lib/__fixtures__/job';

describe('JobPanels', () => {
	it('starts on the Disc tab with no initial search type', () => {
		const panels = new JobPanels();
		expect(panels.tab).toBe('disc');
		expect(panels.titleInitialType).toBeUndefined();
	});

	it('show switches tabs without touching the initial search type', () => {
		const panels = new JobPanels();
		panels.searchSeries();
		panels.show('log');
		expect(panels.tab).toBe('log');
		expect(panels.titleInitialType).toBe('tv');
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

	it('openSearch opens the given search tab', () => {
		const panels = new JobPanels();
		panels.openSearch('episodes');
		expect(panels.tab).toBe('episodes');
		panels.openSearch('title');
		expect(panels.tab).toBe('title');
	});

	it('openSearch on the Title tab clears the initial search type', () => {
		const panels = new JobPanels();
		panels.titleInitialType = 'tv';
		panels.openSearch('title');
		expect(panels.titleInitialType).toBeUndefined();
	});

	it('keeps the initial search type when the Episodes tab opens', () => {
		const panels = new JobPanels();
		panels.titleInitialType = 'tv';
		panels.openSearch('episodes');
		expect(panels.titleInitialType).toBe('tv');
	});

	it('searchSeries opens the Title tab on the tv search type', () => {
		const panels = new JobPanels();
		panels.openSearch('episodes');
		panels.searchSeries();
		expect(panels.tab).toBe('title');
		expect(panels.titleInitialType).toBe('tv');
	});
});

describe('visibleTabs', () => {
	it('Title but no Episodes for a film at review', () => {
		expect(visibleTabs(createJob({ status: 'awaiting_review', disc_type: 'bluray', media_type: 'movie' }))).toEqual([
			'disc',
			'title',
			'metadata',
			'log'
		]);
	});

	it('Title and Episodes for a TV video disc at review', () => {
		expect(visibleTabs(createJob({ status: 'awaiting_review', disc_type: 'dvd', media_type: 'tv' }))).toEqual([
			'disc',
			'title',
			'episodes',
			'metadata',
			'log'
		]);
	});

	it('no Episodes for a CD, whatever its media type', () => {
		expect(visibleTabs(createJob({ status: 'awaiting_review', disc_type: 'cd', media_type: 'tv' }))).toEqual([
			'disc',
			'title',
			'metadata',
			'log'
		]);
	});

	it('no search tabs while ripping (can_resolve false)', () => {
		expect(visibleTabs(createJob({ status: 'ripping', disc_type: 'dvd', media_type: 'tv' }))).toEqual([
			'disc',
			'metadata',
			'log'
		]);
	});

	it('search tabs back at ripped', () => {
		expect(visibleTabs(createJob({ status: 'ripped', disc_type: 'dvd', media_type: 'tv' }))).toEqual([
			'disc',
			'title',
			'episodes',
			'metadata',
			'log'
		]);
		expect(visibleTabs(createJob({ status: 'ripped_partial', disc_type: 'cd' }))).toContain('title');
	});

	it('Title for a disc of unknown kind, like a video disc', () => {
		expect(visibleTabs(createJob({ status: 'awaiting_review', disc_type: 'unknown' }))).toContain('title');
	});

	it('no search tabs for a data disc', () => {
		expect(visibleTabs(createJob({ status: 'awaiting_review', disc_type: 'data' }))).toEqual([
			'disc',
			'metadata',
			'log'
		]);
	});
});
