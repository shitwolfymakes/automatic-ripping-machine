import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, within } from '$lib/testing/render';
import type { JobView, TrackView } from '$lib/types/api.gen';
import { readJobMetadata } from '$lib/jobs/metadata';
import { reviewGateOf } from '$lib/jobs/review-gate';
import { createJob } from '$lib/__fixtures__/job';
import { BLADE_RUNNER_ACCEPTED } from '$lib/__fixtures__/identify-report';
import { bladeRunnerTracks } from '$lib/__fixtures__/version-sets';
import JobReviewFacts from '../JobReviewFacts.svelte';

interface Options {
	tracks?: TrackView[];
	sessionName?: string | null;
	canEdit?: boolean;
}

function renderFacts(job: JobView, options: Options = {}) {
	const handlers = { onsearch: vi.fn(), onchangesession: vi.fn(), onsetversions: vi.fn() };
	renderComponent(JobReviewFacts, {
		props: {
			job,
			jobMeta: readJobMetadata(job.metadata_json, job),
			tracks: options.tracks ?? [],
			gate: reviewGateOf(job, undefined, false),
			sessionName: options.sessionName ?? null,
			canEdit: options.canEdit ?? true,
			...handlers
		}
	});
	return handlers;
}

function row(label: string): HTMLElement {
	return screen.getByText(label, { selector: 'dt' }).parentElement as HTMLElement;
}

const actions = (overrides: Partial<JobView['actions']>) => ({ ...createJob().actions, ...overrides });

describe('JobReviewFacts', () => {
	afterEach(cleanup);

	it('shows the match explanation under Match', () => {
		renderFacts(
			createJob({
				status: 'awaiting_review',
				metadata_json: { identity: { provider: 'tmdb' }, identify_report: BLADE_RUNNER_ACCEPTED } as never
			})
		);
		const match = row('Match');
		expect(match).toHaveTextContent('Matched on TMDb');
		expect(within(match).getByTestId('match-why')).toBeInTheDocument();
	});

	it('Search again opens the search tab and hides when the job cannot resolve', async () => {
		const { onsearch } = renderFacts(createJob({ actions: actions({ can_resolve: true }) }));
		await fireEvent.click(within(row('Match')).getByRole('button', { name: 'Search again' }));
		expect(onsearch).toHaveBeenCalledWith('title');
		cleanup();

		const cd = renderFacts(createJob({ disc_type: 'cd', actions: actions({ can_resolve: true }) }));
		await fireEvent.click(screen.getByRole('button', { name: 'Search again' }));
		expect(cd.onsearch).toHaveBeenCalledWith('music');
		cleanup();

		renderFacts(createJob({ actions: actions({ can_resolve: false }) }));
		expect(screen.queryByRole('button', { name: 'Search again' })).toBeNull();
	});

	it('Session shows None yet and a Change button that opens the dialog', async () => {
		const { onchangesession } = renderFacts(createJob({ actions: actions({ can_apply: true }) }));
		const session = row('Session');
		expect(session).toHaveTextContent('None yet');
		await fireEvent.click(within(session).getByRole('button', { name: 'Change' }));
		expect(onchangesession).toHaveBeenCalledTimes(1);
		cleanup();

		renderFacts(createJob({ actions: actions({ can_apply: false }) }), { sessionName: 'Movies HQ' });
		expect(row('Session')).toHaveTextContent('Movies HQ');
		expect(screen.queryByRole('button', { name: 'Change' })).toBeNull();
	});

	it('Versions is a switch at review and text after the rip starts', async () => {
		const { onsetversions } = renderFacts(createJob({ status: 'awaiting_review' }), { tracks: bladeRunnerTracks() });
		const group = within(row('Versions')).getByRole('radiogroup', { name: 'Versions to rip' });
		await fireEvent.click(within(group).getByRole('radio', { name: 'Every version' }));
		expect(onsetversions).toHaveBeenCalledWith(false);
		cleanup();

		renderFacts(createJob({ status: 'ripping' }), { tracks: bladeRunnerTracks() });
		expect(within(row('Versions')).getByText('One per film')).toBeInTheDocument();
		expect(screen.queryByRole('radiogroup')).toBeNull();
	});

	it('Episodes row on a TV job opens episode matching', async () => {
		const { onsearch } = renderFacts(
			createJob({
				status: 'awaiting_review',
				media_type: 'tv',
				has_series: true,
				metadata_json: {
					identity_claims: { sources: { 'placement:episode_runtime:tvdb': { status: 'ok' } } }
				} as never
			})
		);
		const episodes = screen.getByTestId('episode-status');
		expect(episodes).toHaveAttribute('data-state', 'matched');
		await fireEvent.click(within(episodes).getByRole('button'));
		expect(onsearch).toHaveBeenCalledWith('episodes');
	});

	it('a non-admin sees no Change and no Versions switch', () => {
		renderFacts(createJob({ status: 'awaiting_review', actions: actions({ can_apply: true }) }), {
			tracks: bladeRunnerTracks(),
			canEdit: false
		});
		expect(screen.queryByRole('button', { name: 'Change' })).toBeNull();
		expect(screen.queryByRole('radiogroup')).toBeNull();
		expect(within(row('Versions')).getByText('One per film')).toBeInTheDocument();
	});
});
