// Open arms the coverage tool reports that are Svelte's, not the component's:
// each text `{...}` below compiles to `(...) ?? ''`, and none can be nullish.
// In the line naming the other releases (inside `tocCandidateCount > 1`): the
// release count and the name of the button that picks another (a ternary of
// two strings). In each shortlist row: the row's title and its note (inside
// `row.note`), strings. The held candidate's provider label (inside
// `held.provider`), a string.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor } from '$lib/testing/render';
import IdentitySuggestionBanner from '../IdentitySuggestionBanner.svelte';
import { createJob } from '../../../__fixtures__/job';
import { ApiError, NETWORK_ERROR_MESSAGE } from '$lib/api/client';
import type { IdentifyReport, JobView, ReportCandidate } from '$lib/types/api.gen';
import { posterSrc } from '$lib/match/poster';
import { TOTAL_RECALL_SHORTLIST, candidate, feature, report } from '$lib/__fixtures__/identify-report';

vi.mock('$lib/api/jobs', () => ({
	acceptIdentitySuggestion: vi.fn(() => Promise.resolve({ job: {}, fan_out: [] }))
}));

import { acceptIdentitySuggestion } from '$lib/api/jobs';
const mockAccept = vi.mocked(acceptIdentitySuggestion);

const HELD = candidate({
	title: 'Iron Man',
	year: 2008,
	poster_url: 'https://image.tmdb.org/t/p/w500/abc.jpg',
	score: 88,
	features: [feature('title_fit', 1, 'all words')]
});

/** A job whose identify report holds `held` (merged over Iron Man); null holds nothing. */
function heldJob(held: Partial<ReportCandidate> | null = {}, over: Partial<IdentifyReport> = {}): JobView {
	const top = { ...HELD, ...held };
	const identify_report = held
		? report({ decision: 'accept', candidates: [top], held: top, hold_reasons: ['auto_apply_off'], ...over })
		: report({ decision: 'accept', candidates: [HELD] });
	return createJob({
		id: 'job_held',
		status: 'awaiting_review',
		title: 'MY_DISC',
		wait_start_time: null,
		metadata_json: { identify_report, flags: { unidentified: true } }
	});
}

function renderBanner(job: JobView, canAct = true, withSearch = true) {
	const onaccepted = vi.fn();
	const onsearch = withSearch ? vi.fn() : undefined;
	renderComponent(IdentitySuggestionBanner, { props: { job, canAct, onaccepted, onsearch } });
	return { onaccepted, onsearch };
}

describe('IdentitySuggestionBanner', () => {
	afterEach(() => {
		cleanup();
		vi.clearAllMocks();
	});

	it('says when several releases fit the disc track layout', () => {
		const toc_candidates = [{ id: 'a' }, { id: 'b' }, { id: 'c' }];
		renderBanner(
			heldJob({ kind: 'music', provider: 'musicbrainz' }, { toc_candidates, hold_reasons: ['ambiguous_toc'] })
		);
		expect(
			screen.getByText("One of 3 releases that fit this disc's track layout. Use Search instead to pick another.")
		).toBeInTheDocument();
	});

	it('points at the Search tab for several fits when the banner has no search of its own', () => {
		const toc_candidates = [{ id: 'a' }, { id: 'b' }];
		renderBanner(heldJob({ kind: 'music', provider: 'musicbrainz' }, { toc_candidates }), true, false);
		expect(
			screen.getByText("One of 2 releases that fit this disc's track layout. Use the Title tab to pick another.")
		).toBeInTheDocument();
	});

	it('says nothing about the track layout for a single fit', () => {
		renderBanner(heldJob({}, { toc_candidates: [{ id: 'a' }] }));
		expect(screen.queryByText(/track layout/)).not.toBeInTheDocument();
		cleanup();
		renderBanner(heldJob());
		expect(screen.queryByText(/track layout/)).not.toBeInTheDocument();
	});

	it('shows the match with no track-layout line when the report has no candidate list', () => {
		renderBanner(heldJob({}, { toc_candidates: undefined }));
		expect(screen.getByText('Iron Man (2008)')).toBeInTheDocument();
		expect(screen.queryByText(/track layout/)).not.toBeInTheDocument();
	});

	it('shows the match, the source and the poster', () => {
		renderBanner(heldJob());
		expect(screen.getByTestId('identity-suggestion')).toBeInTheDocument();
		expect(screen.getByText('ARM found a match')).toBeInTheDocument();
		expect(screen.getByText('Iron Man (2008)')).toBeInTheDocument();
		expect(screen.getByText('from TMDb')).toBeInTheDocument();
		const img = screen.getByRole('img', { name: 'Iron Man' });
		expect(img).toHaveAttribute('src', posterSrc('https://image.tmdb.org/t/p/w500/abc.jpg'));
		expect(screen.getByRole('button', { name: 'Use this title' })).toBeInTheDocument();
		expect(screen.getByRole('button', { name: 'Search instead' })).toBeInTheDocument();
	});

	it('shows the title alone without a year, an unknown provider id as is, and no poster when absent', () => {
		renderBanner(heldJob({ year: null, provider: 'elsewhere', poster_url: null }));
		expect(screen.getByText('Iron Man')).toBeInTheDocument();
		expect(screen.getByText('from elsewhere')).toBeInTheDocument();
		expect(screen.queryByRole('img')).toBeNull();
	});

	it('names no source when the held candidate has no provider', () => {
		renderBanner(heldJob({ provider: null }));
		expect(screen.getByText('Iron Man (2008)')).toBeInTheDocument();
		expect(screen.queryByText(/^from /)).toBeNull();
	});

	it('Use this title accepts the suggestion, then calls onaccepted', async () => {
		const { onaccepted } = renderBanner(heldJob());
		await fireEvent.click(screen.getByRole('button', { name: 'Use this title' }));
		await waitFor(() => expect(mockAccept).toHaveBeenCalledWith('job_held'));
		await waitFor(() => expect(onaccepted).toHaveBeenCalledWith({ job: {}, fan_out: [] }));
	});

	it('disables Use this title while the request is in flight and keeps it disabled after success', async () => {
		let release: (v: unknown) => void = () => {};
		mockAccept.mockImplementationOnce(() => new Promise((r) => (release = r)) as never);
		const { onaccepted } = renderBanner(heldJob());
		const btn = screen.getByRole('button', { name: 'Use this title' });
		await fireEvent.click(btn);
		await waitFor(() => expect(btn).toBeDisabled());
		release({ job: {}, fan_out: [] });
		await waitFor(() => expect(onaccepted).toHaveBeenCalled());
		// The banner goes once the parent refreshes the job; until then a second
		// click would only meet a 409 (the suggestion is already applied).
		expect(btn).toBeDisabled();
	});

	it('a rejected accept shows the detail inline and keeps the banner', async () => {
		mockAccept.mockRejectedValueOnce(new ApiError(409, 'job x has no identity suggestion to accept', null));
		const { onaccepted } = renderBanner(heldJob());
		await fireEvent.click(screen.getByRole('button', { name: 'Use this title' }));
		expect(await screen.findByText('job x has no identity suggestion to accept')).toBeInTheDocument();
		expect(screen.getByTestId('identity-suggestion')).toBeInTheDocument();
		expect(screen.getByRole('button', { name: 'Use this title' })).not.toBeDisabled();
		expect(onaccepted).not.toHaveBeenCalled();
	});

	it('a network failure shows the network message', async () => {
		mockAccept.mockRejectedValueOnce(new TypeError('Failed to fetch'));
		renderBanner(heldJob());
		await fireEvent.click(screen.getByRole('button', { name: 'Use this title' }));
		expect(await screen.findByText(NETWORK_ERROR_MESSAGE)).toBeInTheDocument();
	});

	it('Search instead calls onsearch', async () => {
		const { onsearch } = renderBanner(heldJob());
		await fireEvent.click(screen.getByRole('button', { name: 'Search instead' }));
		expect(onsearch).toHaveBeenCalledTimes(1);
		expect(mockAccept).not.toHaveBeenCalled();
	});

	it('offers no Search instead without onsearch (the job page has its own search panel)', () => {
		renderBanner(heldJob(), true, false);
		expect(screen.getByRole('button', { name: 'Use this title' })).toBeInTheDocument();
		expect(screen.queryByRole('button', { name: 'Search instead' })).toBeNull();
	});

	it('a guest sees the banner text but no buttons', () => {
		renderBanner(heldJob(), false);
		expect(screen.getByText('Iron Man (2008)')).toBeInTheDocument();
		expect(screen.queryByRole('button', { name: 'Use this title' })).toBeNull();
		expect(screen.queryByRole('button', { name: 'Search instead' })).toBeNull();
	});

	it('hides once an accept released the hold, though the rows and the pick stay', () => {
		const job = heldJob();
		job.metadata_json!.identify_report = { ...TOTAL_RECALL_SHORTLIST, held: null, hold_reasons: [], picked: 1 };
		renderBanner(job);
		expect(screen.queryByTestId('identity-suggestion')).toBeNull();
		expect(screen.queryByTestId('identity-shortlist')).toBeNull();
	});

	it('renders nothing when the report holds nothing', () => {
		renderBanner(heldJob(null));
		expect(screen.queryByTestId('identity-suggestion')).toBeNull();
	});

	describe('a shortlist of close titles', () => {
		const shortlistJob = () =>
			createJob({
				id: 'job_held',
				status: 'awaiting_review',
				title: 'TOTAL_RECALL',
				wait_start_time: null,
				metadata_json: { identify_report: TOTAL_RECALL_SHORTLIST, flags: { unidentified: true } }
			});

		it('lists each row with its kind, runtime and score, and the disc runtime', () => {
			renderBanner(shortlistJob());
			expect(screen.getByText('Several titles fit this disc')).toBeInTheDocument();
			expect(screen.getByText(/the disc runs 113 min/)).toBeInTheDocument();
			const rows = screen.getAllByTestId('shortlist-row');
			expect(rows).toHaveLength(2);
			expect(rows[0]).toHaveTextContent('Total Recall (1990)');
			expect(rows[0]).toHaveTextContent('113 min');
			expect(rows[0]).toHaveTextContent('71');
			expect(rows[1]).toHaveTextContent('Total Recall (2012)');
			expect(rows[1]).toHaveTextContent('runtime far off');
			expect(screen.queryByRole('button', { name: 'Use this title' })).toBeNull();
		});

		it('Use this accepts that row by its index, then calls onaccepted', async () => {
			const { onaccepted } = renderBanner(shortlistJob());
			await fireEvent.click(screen.getAllByRole('button', { name: 'Use this' })[1]);
			await waitFor(() => expect(mockAccept).toHaveBeenCalledWith('job_held', 1));
			await waitFor(() => expect(onaccepted).toHaveBeenCalled());
		});

		it('a refused pick shows the detail inline and keeps the shortlist', async () => {
			mockAccept.mockRejectedValueOnce(new ApiError(502, "could not fetch 'Total Recall' from its provider", null));
			renderBanner(shortlistJob());
			await fireEvent.click(screen.getAllByRole('button', { name: 'Use this' })[0]);
			expect(await screen.findByText("could not fetch 'Total Recall' from its provider")).toBeInTheDocument();
			expect(screen.getAllByTestId('shortlist-row')).toHaveLength(2);
		});

		it('None of these hands off to the search', async () => {
			const { onsearch } = renderBanner(shortlistJob());
			await fireEvent.click(screen.getByRole('button', { name: 'None of these, search' }));
			expect(onsearch).toHaveBeenCalledTimes(1);
		});

		it('offers no None of these without onsearch (the job page has its own search panel)', () => {
			renderBanner(shortlistJob(), true, false);
			expect(screen.getAllByRole('button')).toHaveLength(screen.getAllByTestId('shortlist-row').length);
			expect(screen.queryByRole('button', { name: 'None of these, search' })).toBeNull();
		});

		it('a guest sees the rows but no buttons', () => {
			renderBanner(shortlistJob(), false);
			expect(screen.getAllByTestId('shortlist-row')).toHaveLength(2);
			expect(screen.queryByRole('button')).toBeNull();
		});

		it('says nothing about the disc runtime when it has none', () => {
			const job = shortlistJob();
			job.metadata_json!.identify_report = { ...TOTAL_RECALL_SHORTLIST, disc_runtime_minutes: null };
			renderBanner(job);
			expect(screen.getByText('Pick the right one.')).toBeInTheDocument();
			expect(screen.queryByText(/the disc runs/)).toBeNull();
		});

		it('a close hold with no rows to pick shows the held match instead', () => {
			const job = shortlistJob();
			job.metadata_json!.identify_report = { ...TOTAL_RECALL_SHORTLIST, shortlist: 0 };
			renderBanner(job);
			expect(screen.queryByTestId('identity-shortlist')).toBeNull();
			expect(screen.getByTestId('identity-suggestion')).toHaveTextContent('Total Recall (1990)');
		});
	});

	it('shows Why this match under a held single match', () => {
		renderBanner(heldJob());
		expect(screen.getByText('Why this match')).toBeInTheDocument();
	});
});
