// A metadata search's progress flag, its error line and its paging state,
// shared by the title searches; the caller owns the results.
import type { ProviderRecordView } from '$lib/types/api.gen';
import { errorMessage } from '$lib/utils/errors';

export interface SearchMessages {
	/** Shown when the answer has no candidates. */
	empty: string;
	/** Shown when the request rejects with something that is not an Error. */
	failed: string;
}

/** The IMDb id lookup's two lines. */
export const IMDB_LOOKUP: SearchMessages = { empty: 'No match found for that IMDb ID.', failed: 'IMDb lookup failed' };

/**
 * One page of a search: its candidates and whether the provider has a next
 * page. `detail` is set when the provider failed (a timeout, an upstream
 * error): the backend answers 200 with no rows and the reason.
 */
export interface SearchPage {
	candidates: ProviderRecordView[];
	has_more?: boolean;
	detail?: string | null;
}

/**
 * `incoming` appended to `existing`, skipping any candidate whose provider id
 * is already listed. A candidate without a provider id is always kept.
 */
export function appendCandidates(existing: ProviderRecordView[], incoming: ProviderRecordView[]): ProviderRecordView[] {
	const listed = (id: string, before: ProviderRecordView[]) => before.some((c) => c.provider_id === id);
	const fresh = incoming.filter(
		(c, i) => c.provider_id == null || !(listed(c.provider_id, existing) || listed(c.provider_id, incoming.slice(0, i)))
	);
	return [...existing, ...fresh];
}

export class MetadataSearch {
	/** A request is in flight. */
	searching = $state(false);
	/** The line under the form: no match, or why the request failed. */
	error = $state<string | null>(null);
	/** The last page answered full, so the provider may have another. */
	hasMore = $state(false);
	/** The next page is being fetched. */
	loadingMore = $state(false);
	/** The page the results run to. */
	private page = 1;
	/** Counts resets, so an answer that lands after one is dropped. */
	private resets = 0;

	/**
	 * Forgets the paging state and whatever is in flight: the results they
	 * belonged to are gone, so neither flag waits for an answer that will be
	 * dropped.
	 */
	reset = (): void => {
		this.hasMore = false;
		this.searching = false;
		this.loadingMore = false;
		this.page = 1;
		this.resets++;
	};

	/**
	 * Runs one request. On success, hands its candidates to `onfound` (even
	 * when there are none) before setting the line: the provider's `detail`
	 * when it failed, else the no-match line when nothing came back. An
	 * answer that lands after a reset (a later search) is dropped, so the
	 * list and its paging stay those of the latest search. After a rejection,
	 * sets the failure line and leaves the caller's results alone.
	 */
	run = async (
		request: () => Promise<SearchPage>,
		messages: SearchMessages,
		onfound: (candidates: ProviderRecordView[]) => void
	): Promise<void> => {
		this.reset();
		this.searching = true;
		this.error = null;
		const at = this.resets;
		try {
			const resp = await request();
			if (at !== this.resets) return;
			this.hasMore = resp.has_more === true;
			onfound(resp.candidates);
			if (resp.detail) this.error = resp.detail;
			else if (resp.candidates.length === 0) this.error = messages.empty;
		} catch (e) {
			this.error = errorMessage(e, messages.failed);
		} finally {
			if (at === this.resets) this.searching = false;
		}
	};

	/**
	 * Fetches the next page and hands its candidates to `onmore`. An empty page
	 * ends the paging; a failure, or a page the provider answered with
	 * `detail`, sets the error line and keeps the button, the page unmoved. A
	 * page that lands after a reset (a new search) is dropped, and a click
	 * while a page is pending does nothing.
	 */
	loadMore = async (
		request: (page: number) => Promise<SearchPage>,
		failed: string,
		onmore: (candidates: ProviderRecordView[]) => void
	): Promise<void> => {
		if (this.loadingMore) return;
		this.loadingMore = true;
		this.error = null;
		const at = this.resets;
		try {
			const resp = await request(this.page + 1);
			if (at !== this.resets) return;
			if (resp.detail) {
				this.error = resp.detail;
				return;
			}
			this.page += 1;
			this.hasMore = resp.has_more === true && resp.candidates.length > 0;
			onmore(resp.candidates);
		} catch (e) {
			if (at === this.resets) this.error = errorMessage(e, failed);
		} finally {
			if (at === this.resets) this.loadingMore = false;
		}
	};
}
