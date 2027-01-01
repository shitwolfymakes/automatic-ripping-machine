import { describe, it, expect, vi } from 'vitest';
import type { ProviderRecordView } from '$lib/types/api.gen';
import { IMDB_LOOKUP, MetadataSearch, appendCandidates, type SearchMessages } from '../metadata-search.svelte';

const MESSAGES: SearchMessages = { empty: 'nothing', failed: 'broke' };
const candidate = (title: string) => ({ title }) as unknown as ProviderRecordView;

describe('MetadataSearch', () => {
	it('starts idle with no error', () => {
		const s = new MetadataSearch();
		expect(s.searching).toBe(false);
		expect(s.error).toBeNull();
	});

	it('is searching while the request is pending and not after it resolves', async () => {
		const s = new MetadataSearch();
		let resolve!: (v: { candidates: ProviderRecordView[] }) => void;
		const pending = s.run(
			() => new Promise((r) => (resolve = r)),
			MESSAGES,
			() => {}
		);
		expect(s.searching).toBe(true);
		resolve({ candidates: [candidate('a')] });
		await pending;
		expect(s.searching).toBe(false);
	});

	it('clears the previous error when a run starts', async () => {
		const s = new MetadataSearch();
		s.error = 'old';
		let resolve!: (v: { candidates: ProviderRecordView[] }) => void;
		const pending = s.run(
			() => new Promise((r) => (resolve = r)),
			MESSAGES,
			() => {}
		);
		expect(s.error).toBeNull();
		resolve({ candidates: [candidate('a')] });
		await pending;
	});

	it('hands the candidates to onfound once and leaves no error', async () => {
		const s = new MetadataSearch();
		const found = [candidate('a'), candidate('b')];
		const onfound = vi.fn();
		await s.run(async () => ({ candidates: found }), MESSAGES, onfound);
		expect(onfound).toHaveBeenCalledTimes(1);
		expect(onfound).toHaveBeenCalledWith(found);
		expect(s.error).toBeNull();
	});

	it('hands an empty list to onfound before setting the empty line', async () => {
		const s = new MetadataSearch();
		let errorAtFound: string | null | undefined;
		const onfound = vi.fn(() => (errorAtFound = s.error));
		await s.run(async () => ({ candidates: [] }), MESSAGES, onfound);
		expect(onfound).toHaveBeenCalledTimes(1);
		expect(onfound).toHaveBeenCalledWith([]);
		expect(errorAtFound).toBeNull();
		expect(s.error).toBe('nothing');
		expect(s.searching).toBe(false);
	});

	it('shows an Error message and skips onfound when the request rejects', async () => {
		const s = new MetadataSearch();
		const onfound = vi.fn();
		await s.run(() => Promise.reject(new Error('boom')), MESSAGES, onfound);
		expect(onfound).not.toHaveBeenCalled();
		expect(s.error).toBe('boom');
		expect(s.searching).toBe(false);
	});

	it('shows the failed line when the rejection is not an Error', async () => {
		const s = new MetadataSearch();
		const onfound = vi.fn();
		await s.run(() => Promise.reject('nope'), MESSAGES, onfound);
		expect(onfound).not.toHaveBeenCalled();
		expect(s.error).toBe('broke');
		expect(s.searching).toBe(false);
	});

	it("shows the provider's detail instead of the empty line when it failed", async () => {
		const s = new MetadataSearch();
		const onfound = vi.fn();
		await s.run(() => Promise.resolve({ candidates: [], detail: 'omdb timed out' }), MESSAGES, onfound);
		expect(onfound).toHaveBeenCalledWith([]);
		expect(s.error).toBe('omdb timed out');
	});
});

describe('IMDB_LOOKUP', () => {
	it('carries the IMDb lookup lines', () => {
		expect(IMDB_LOOKUP).toEqual({ empty: 'No match found for that IMDb ID.', failed: 'IMDb lookup failed' });
	});
});

describe('appendCandidates', () => {
	const c = (title: string, provider_id: string | null) => ({ title, provider_id }) as unknown as ProviderRecordView;

	it('appends the new rows after the existing ones', () => {
		expect(appendCandidates([c('a', '1')], [c('b', '2')]).map((x) => x.title)).toEqual(['a', 'b']);
	});

	it('skips a row whose provider id is already listed', () => {
		expect(appendCandidates([c('a', '1')], [c('a again', '1'), c('b', '2')]).map((x) => x.title)).toEqual(['a', 'b']);
	});

	it('skips a repeat within the new page', () => {
		expect(appendCandidates([], [c('b', '2'), c('b again', '2')]).map((x) => x.title)).toEqual(['b']);
	});

	it('keeps rows without a provider id', () => {
		expect(appendCandidates([c('a', null)], [c('b', null)])).toHaveLength(2);
	});
});

describe('MetadataSearch paging', () => {
	const page = (titles: string[], has_more: boolean) => ({ candidates: titles.map(candidate), has_more });

	it('takes hasMore from the first page', async () => {
		const s = new MetadataSearch();
		await s.run(
			() => Promise.resolve(page(['a'], true)),
			MESSAGES,
			() => {}
		);
		expect(s.hasMore).toBe(true);
	});

	it('asks for the page after the last and hands over its rows', async () => {
		const s = new MetadataSearch();
		await s.run(
			() => Promise.resolve(page(['a'], true)),
			MESSAGES,
			() => {}
		);
		const request = vi.fn().mockResolvedValue(page(['b'], true));
		const onmore = vi.fn();
		await s.loadMore(request, 'broke', onmore);
		await s.loadMore(request, 'broke', onmore);
		expect(request.mock.calls.map((c) => c[0])).toEqual([2, 3]);
		expect(onmore).toHaveBeenCalledTimes(2);
	});

	it('is loading while the page is pending', async () => {
		const s = new MetadataSearch();
		let resolve!: (v: ReturnType<typeof page>) => void;
		const pending = s.loadMore(
			() => new Promise((r) => (resolve = r)),
			'broke',
			() => {}
		);
		expect(s.loadingMore).toBe(true);
		resolve(page([], false));
		await pending;
		expect(s.loadingMore).toBe(false);
	});

	it('stops paging when the provider says so or the page is empty', async () => {
		const s = new MetadataSearch();
		await s.run(
			() => Promise.resolve(page(['a'], true)),
			MESSAGES,
			() => {}
		);
		await s.loadMore(
			() => Promise.resolve(page(['b'], false)),
			'broke',
			() => {}
		);
		expect(s.hasMore).toBe(false);
		await s.run(
			() => Promise.resolve(page(['a'], true)),
			MESSAGES,
			() => {}
		);
		await s.loadMore(
			() => Promise.resolve(page([], true)),
			'broke',
			() => {}
		);
		expect(s.hasMore).toBe(false);
	});

	it('a new run starts over at page 1', async () => {
		const s = new MetadataSearch();
		await s.run(
			() => Promise.resolve(page(['a'], true)),
			MESSAGES,
			() => {}
		);
		await s.loadMore(
			() => Promise.resolve(page(['b'], true)),
			'broke',
			() => {}
		);
		await s.run(
			() => Promise.resolve(page(['c'], true)),
			MESSAGES,
			() => {}
		);
		const request = vi.fn().mockResolvedValue(page([], false));
		await s.loadMore(request, 'broke', () => {});
		expect(request).toHaveBeenCalledWith(2);
	});

	it('a failed page sets the error and keeps the button', async () => {
		const s = new MetadataSearch();
		await s.run(
			() => Promise.resolve(page(['a'], true)),
			MESSAGES,
			() => {}
		);
		await s.loadMore(
			() => Promise.reject('x'),
			'broke',
			() => {}
		);
		expect(s.error).toBe('broke');
		expect(s.hasMore).toBe(true);
		expect(s.loadingMore).toBe(false);
	});

	it('reset forgets the paging state', async () => {
		const s = new MetadataSearch();
		await s.run(
			() => Promise.resolve(page(['a'], true)),
			MESSAGES,
			() => {}
		);
		s.reset();
		expect(s.hasMore).toBe(false);
	});

	it('drops a page that lands after the results were reset', async () => {
		const s = new MetadataSearch();
		await s.run(
			() => Promise.resolve(page(['a'], true)),
			MESSAGES,
			() => {}
		);
		let resolve!: (v: ReturnType<typeof page>) => void;
		let reject!: (e: unknown) => void;
		const onmore = vi.fn();
		const pending = s.loadMore(() => new Promise((r) => (resolve = r)), 'broke', onmore);
		s.reset();
		resolve(page(['stale'], true));
		await pending;
		expect(onmore).not.toHaveBeenCalled();
		expect(s.hasMore).toBe(false);
		expect(s.loadingMore).toBe(false);
		const failing = s.loadMore(() => new Promise((_r, j) => (reject = j)), 'broke', onmore);
		s.reset();
		reject(new Error('stale failure'));
		await failing;
		expect(s.error).toBeNull();
		const request = vi.fn().mockResolvedValue(page([], false));
		await s.loadMore(request, 'broke', () => {});
		expect(request).toHaveBeenCalledWith(2);
	});

	it('drops a search answer that lands after a later search started', async () => {
		const s = new MetadataSearch();
		let answerFirst!: (v: ReturnType<typeof page>) => void;
		const onfirst = vi.fn();
		const first = s.run(() => new Promise((r) => (answerFirst = r)), MESSAGES, onfirst);
		const onsecond = vi.fn();
		await s.run(() => Promise.resolve(page(['later'], false)), MESSAGES, onsecond);
		answerFirst(page(['stale'], true));
		await first;
		expect(onfirst).not.toHaveBeenCalled();
		expect(onsecond).toHaveBeenCalledTimes(1);
		expect(s.hasMore).toBe(false);
		expect(s.error).toBeNull();
	});

	it('stays searching for the later search when an earlier answer lands first', async () => {
		const s = new MetadataSearch();
		let answerFirst!: (v: ReturnType<typeof page>) => void;
		let answerSecond!: (v: ReturnType<typeof page>) => void;
		const first = s.run(
			() => new Promise((r) => (answerFirst = r)),
			MESSAGES,
			() => {}
		);
		const second = s.run(
			() => new Promise((r) => (answerSecond = r)),
			MESSAGES,
			() => {}
		);
		answerFirst(page(['stale'], true));
		await first;
		expect(s.searching).toBe(true);
		answerSecond(page(['later'], true));
		await second;
		expect(s.searching).toBe(false);
		expect(s.hasMore).toBe(true);
	});

	it('reset stops waiting for a search and a page that are in flight', async () => {
		const s = new MetadataSearch();
		const never = () => new Promise<ReturnType<typeof page>>(() => {});
		void s.run(never, MESSAGES, () => {});
		expect(s.searching).toBe(true);
		s.reset();
		expect(s.searching).toBe(false);
		void s.loadMore(never, 'broke', () => {});
		expect(s.loadingMore).toBe(true);
		s.reset();
		expect(s.loadingMore).toBe(false);
	});

	it("a new search's next page can be asked for while the old search's page is still on its way", async () => {
		const s = new MetadataSearch();
		await s.run(
			() => Promise.resolve(page(['a'], true)),
			MESSAGES,
			() => {}
		);
		let answerOld!: (v: ReturnType<typeof page>) => void;
		const onold = vi.fn();
		const old = s.loadMore(() => new Promise((r) => (answerOld = r)), 'broke', onold);
		await s.run(
			() => Promise.resolve(page(['b'], true)),
			MESSAGES,
			() => {}
		);
		expect(s.loadingMore).toBe(false);
		let answerNew!: (v: ReturnType<typeof page>) => void;
		const onnew = vi.fn();
		const next = s.loadMore(() => new Promise((r) => (answerNew = r)), 'broke', onnew);
		answerOld(page(['stale'], true));
		await old;
		// The old page is dropped and does not end the new page's loading state.
		expect(onold).not.toHaveBeenCalled();
		expect(s.loadingMore).toBe(true);
		answerNew(page(['b2'], false));
		await next;
		expect(onnew).toHaveBeenCalledTimes(1);
		expect(s.loadingMore).toBe(false);
	});

	it('a page the provider failed on shows its detail and keeps the button on the same page', async () => {
		const s = new MetadataSearch();
		await s.run(
			() => Promise.resolve(page(['a'], true)),
			MESSAGES,
			() => {}
		);
		const onmore = vi.fn();
		await s.loadMore(() => Promise.resolve({ candidates: [], detail: 'tmdb timed out' }), 'broke', onmore);
		expect(s.error).toBe('tmdb timed out');
		expect(s.hasMore).toBe(true);
		expect(onmore).not.toHaveBeenCalled();
		const request = vi.fn().mockResolvedValue(page(['b'], false));
		await s.loadMore(request, 'broke', onmore);
		expect(request).toHaveBeenCalledWith(2);
		expect(s.error).toBeNull();
	});

	it('a click while a page is pending does nothing', async () => {
		const s = new MetadataSearch();
		let resolve!: (v: ReturnType<typeof page>) => void;
		const request = vi.fn(() => new Promise<ReturnType<typeof page>>((r) => (resolve = r)));
		const first = s.loadMore(request, 'broke', () => {});
		await s.loadMore(request, 'broke', () => {});
		expect(request).toHaveBeenCalledTimes(1);
		resolve(page(['b'], true));
		await first;
		expect(s.loadingMore).toBe(false);
	});
});
