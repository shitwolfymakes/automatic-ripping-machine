import type { JobView } from '$lib/types/api.gen';
import { videoKindOf } from '$lib/jobs/type';

// The job page's tab bar: which tab is showing and the search type the title search starts with.
export type JobTab = 'disc' | 'title' | 'episodes' | 'metadata' | 'log';
// The tabs that search for the disc's identity.
export type SearchTab = Extract<JobTab, 'title' | 'episodes'>;

// The tab bar's tabs and the one panel under it, for aria-controls / aria-labelledby.
export const JOB_TABPANEL_ID = 'job-tabpanel';
export const jobTabId = (tab: JobTab): string => `job-tab-${tab}`;

export class JobPanels {
	tab = $state<JobTab>('disc');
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

	/** Opens a search tab; the Title tab opens on its default search type. */
	openSearch = (tab: SearchTab): void => {
		if (tab === 'title') this.titleInitialType = undefined;
		this.show(tab);
	};

	/** The tab to show for this job: Disc when the chosen tab is not offered. */
	shown = (job: JobView): JobTab => (visibleTabs(job).includes(this.tab) ? this.tab : 'disc');

	searchSeries = (): void => {
		this.openSearch('title');
		this.titleInitialType = 'tv';
	};
}

/**
 * The tabs a job shows: Title only while the job can be re-identified, and only for discs
 * with a search; Episodes alongside it for a TV video disc.
 */
export function visibleTabs(job: JobView): JobTab[] {
	const { isVideo, isTv } = videoKindOf(job.disc_type, job.media_type);
	if (!job.actions.can_resolve || !(isVideo || job.disc_type === 'cd')) return ['disc', 'metadata', 'log'];
	return isTv ? ['disc', 'title', 'episodes', 'metadata', 'log'] : ['disc', 'title', 'metadata', 'log'];
}
