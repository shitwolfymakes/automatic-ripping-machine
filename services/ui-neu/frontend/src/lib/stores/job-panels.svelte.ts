import type { JobView } from '$lib/types/api.gen';
import { isVideoDiscType } from '$lib/jobs/type';

// The job page's tab bar: which tab is showing, which search the Search tab
// opens on, and the search type the title search starts with.
export type JobTab = 'disc' | 'search' | 'metadata' | 'log';
export type SearchPart = 'title' | 'episodes' | 'music';

// The tab bar's tabs and the one panel under it, for aria-controls / aria-labelledby.
export const JOB_TABPANEL_ID = 'job-tabpanel';
export const jobTabId = (tab: JobTab): string => `job-tab-${tab}`;

export class JobPanels {
	tab = $state<JobTab>('disc');
	searchPart = $state<SearchPart>('title');
	// Search type TitleSearch opens with; set when the episode panel asks for a series search.
	titleInitialType = $state<'movie' | 'tv' | undefined>(undefined);
	// Once shown, the Log panel stays mounted (hidden under other tabs) so its live stream and lines survive tab switches.
	logShown = $state(false);

	show = (tab: JobTab): void => {
		this.tab = tab;
		if (tab === 'log') this.logShown = true;
	};

	/** Another job: its log loads only once its Log tab shows. */
	forgetLog = (): void => {
		this.logShown = this.tab === 'log';
	};

	openSearch = (part: SearchPart): void => {
		if (part === 'title') this.titleInitialType = undefined;
		this.searchPart = part;
		this.tab = 'search';
	};

	/** The tab to show for this job: Disc when the chosen tab is not offered. */
	shown = (job: JobView): JobTab => (visibleTabs(job).includes(this.tab) ? this.tab : 'disc');

	searchSeries = (): void => {
		this.openSearch('title');
		this.titleInitialType = 'tv';
	};
}

/** The tabs a job shows: Search only while the job can be re-identified, and only for discs with a search. */
export function visibleTabs(job: JobView): JobTab[] {
	const searchable = isVideoDiscType(job.disc_type) || job.disc_type === 'cd';
	return job.actions.can_resolve && searchable ? ['disc', 'search', 'metadata', 'log'] : ['disc', 'metadata', 'log'];
}
