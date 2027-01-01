import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, within } from '$lib/testing/render';
import type { JobView, TrackView } from '$lib/types/api.gen';
import { readJobMetadata } from '$lib/jobs/metadata';
import { reviewGateOf } from '$lib/jobs/review-gate';
import { createJob, plan } from '$lib/__fixtures__/job';
import { BLADE_RUNNER_ACCEPTED } from '$lib/__fixtures__/identify-report';
import { bladeRunnerTracks } from '$lib/__fixtures__/version-sets';
import JobReviewFacts from '../JobReviewFacts.svelte';

interface Options {
	tracks?: TrackView[];
	sessionName?: string | null;
	canEdit?: boolean;
}

function renderFacts(job: JobView, options: Options = {}) {
	const handlers = { onsearch: vi.fn(), onchangesession: vi.fn(), onsetversions: vi.fn(), onsetripmethod: vi.fn() };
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

	it('Search again opens the Title tab and hides when the job cannot resolve', async () => {
		const { onsearch } = renderFacts(createJob({ actions: actions({ can_resolve: true }) }));
		await fireEvent.click(within(row('Match')).getByRole('button', { name: 'Search again' }));
		expect(onsearch).toHaveBeenCalledWith('title');
		cleanup();

		const cd = renderFacts(createJob({ disc_type: 'cd', actions: actions({ can_resolve: true }) }));
		await fireEvent.click(screen.getByRole('button', { name: 'Search again' }));
		expect(cd.onsearch).toHaveBeenCalledWith('title');
		cleanup();

		renderFacts(createJob({ actions: actions({ can_resolve: false }) }));
		expect(screen.queryByRole('button', { name: 'Search again' })).toBeNull();
	});

	it('lays its facts out as lines', () => {
		renderFacts(createJob());
		expect(row('Match').closest('dl')).toHaveAttribute('data-variant', 'lines');
	});

	it('offers Find a match when the job has no match yet', async () => {
		const { onsearch } = renderFacts(createJob({ title: null, actions: actions({ can_resolve: true }) }));
		await fireEvent.click(within(row('Match')).getByRole('button', { name: 'Find a match' }));
		expect(onsearch).toHaveBeenCalledWith('title');
		expect(screen.queryByRole('button', { name: 'Search again' })).toBeNull();
	});

	it('Session shows None set and a Change button that opens the dialog', async () => {
		const { onchangesession } = renderFacts(
			createJob({ status: 'awaiting_review', actions: actions({ can_apply: true }) })
		);
		const session = row('Session');
		expect(session).toHaveTextContent(/^Session\s*None set\s*Change$/);
		await fireEvent.click(within(session).getByRole('button', { name: 'Change' }));
		expect(onchangesession).toHaveBeenCalledTimes(1);
		cleanup();

		renderFacts(createJob({ actions: actions({ can_apply: false }) }), { sessionName: 'Movies HQ' });
		expect(row('Session')).toHaveTextContent('Movies HQ');
		expect(screen.queryByRole('button', { name: 'Change' })).toBeNull();
	});

	it('Session says None set only before the rip or while a ripped disc waits for one', () => {
		for (const status of ['ripped', 'ripped_awaiting_identify'] as const) {
			renderFacts(createJob({ status, actions: actions({ can_apply: true }) }));
			expect(row('Session')).toHaveTextContent('None set');
			expect(within(row('Session')).getByRole('button', { name: 'Change' })).toBeInTheDocument();
			cleanup();
		}

		// Ripping or ended, where a session applied after the rip or routed by default has no name here.
		for (const status of ['ripping', 'failed', 'abandoned'] as const) {
			renderFacts(createJob({ status }));
			expect(screen.queryByText('Session', { selector: 'dt' }), status).toBeNull();
			cleanup();
		}
	});

	it('an unmatched CD asks for a release, with no video detail', () => {
		renderFacts(
			createJob({
				status: 'awaiting_review',
				disc_type: 'cd',
				media_type: 'music',
				title: '',
				year: 1999,
				actions: actions({ can_resolve: false })
			})
		);
		expect(row('Match').querySelector('dd')).toHaveTextContent(/^No match, pick a release with Search$/);
	});

	it('a matched CD reads its provider with no video detail', () => {
		renderFacts(
			createJob({
				status: 'awaiting_review',
				disc_type: 'cd',
				media_type: 'music',
				title: 'Kind of Blue',
				year: 1959,
				actions: actions({ can_resolve: false }),
				metadata_json: { identity: { provider: 'musicbrainz' } } as never
			})
		);
		expect(row('Match').querySelector('dd')).toHaveTextContent(/^Matched on MusicBrainz$/);
	});

	it('a disc of unknown kind gets the video facts', () => {
		renderFacts(createJob({ status: 'awaiting_review', disc_type: 'unknown' }));
		expect(row('Match')).toBeInTheDocument();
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
				actions: actions({ can_resolve: true }),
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

	it('Episodes row is text once the identity is locked, since the Episodes tab is gone', () => {
		const { onsearch } = renderFacts(
			createJob({
				status: 'ripping',
				media_type: 'tv',
				has_series: true,
				actions: actions({ can_resolve: false }),
				metadata_json: {
					identity_claims: { sources: { 'placement:episode_runtime:tvdb': { status: 'ok' } } }
				} as never
			})
		);
		const episodes = screen.getByTestId('episode-status');
		expect(episodes).toHaveAttribute('data-state', 'matched');
		expect(episodes).toHaveTextContent('Episodes matched');
		expect(within(episodes).queryByRole('button')).toBeNull();
		expect(onsearch).not.toHaveBeenCalled();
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

	it('says how the disc will rip, until the rip starts', () => {
		renderFacts(createJob({ status: 'awaiting_review', rip_plan: plan('mkv_all') }));
		expect(screen.getByTestId('rip-row')).toHaveTextContent('Full disc 4 titles, about 40 GB');
		cleanup();
		renderFacts(createJob({ status: 'ripping', rip_invocation: 'mkv_all' }));
		expect(screen.queryByTestId('rip-row')).toBeNull();
	});

	it('Change opens the method choice, with the method in force picked, and Done closes it', async () => {
		const { onsetripmethod } = renderFacts(createJob({ status: 'awaiting_review', rip_plan: plan('per_title') }));
		expect(screen.queryByRole('radiogroup', { name: 'How this disc rips' })).toBeNull();
		await fireEvent.click(screen.getByRole('button', { name: 'Change how this disc rips' }));
		expect(screen.getByRole('radio', { name: 'Auto' })).toBeChecked();
		expect(screen.queryByRole('button', { name: 'Use the settings' })).toBeNull();
		await fireEvent.click(screen.getByRole('radio', { name: 'Full disc' }));
		expect(onsetripmethod).toHaveBeenCalledWith('mkv_all');
		await fireEvent.click(screen.getByRole('button', { name: 'Done changing how this disc rips' }));
		expect(screen.queryByRole('radiogroup', { name: 'How this disc rips' })).toBeNull();
	});

	it('a disc with its own method says so and can follow the settings again', async () => {
		const { onsetripmethod } = renderFacts(
			createJob({
				status: 'awaiting_review',
				rip_plan: plan('mkv_all', { method: 'mkv_all' }),
				metadata_json: { flags: { rip_method_overridden: true } } as never
			})
		);
		expect(screen.getByTestId('rip-reason')).toHaveTextContent('set for this disc');
		await fireEvent.click(screen.getByRole('button', { name: 'Change how this disc rips' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Use the settings' }));
		expect(onsetripmethod).toHaveBeenCalledWith(null);
	});
});
