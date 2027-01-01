// The review card's action buttons, rendered with a real ReviewSections and a
// real DiscReviewJobActions whose callbacks and API calls are faked.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { tick } from 'svelte';
import { renderComponent, screen, fireEvent, cleanup, waitFor } from '$lib/testing/render';
import type { JobView } from '$lib/types/api.gen';
import type { EpisodeState, EpisodeStatus } from '$lib/episodes/status';
import { ReviewSections } from '$lib/stores/review-sections.svelte';
import { DiscReviewJobActions } from '$lib/stores/disc-review-job-actions.svelte';
import { actionsFor, createJob } from '../../../../__fixtures__/job';
import type { ReviewBannerAction } from '$lib/jobs/review-card';
import DiscReviewActions from '../DiscReviewActions.svelte';

vi.mock('$lib/stores/auth', async () => {
	const { derived, writable } = await import('svelte/store');
	const _role = writable<string | null>('admin');
	return {
		role: { subscribe: _role.subscribe },
		isAdmin: derived(_role, (r) => r === 'admin'),
		// Test-only helper, not part of the real module's public API.
		__setRole: (r: string | null) => _role.set(r)
	};
});

vi.mock('$lib/api/jobs', () => ({
	abandonJob: vi.fn(),
	deleteJob: vi.fn(),
	startWaitingJob: vi.fn(),
	pauseWaitingJob: vi.fn(),
	resolveJob: vi.fn()
}));
vi.mock('$lib/api/iso', () => ({ cancelIsoRip: vi.fn() }));

async function setRole(role: string | null) {
	const auth = (await import('$lib/stores/auth')) as unknown as { __setRole: (r: string | null) => void };
	auth.__setRole(role);
}

interface Options {
	job?: JobView;
	isVideo?: boolean;
	isMusic?: boolean;
	hasTitles?: boolean;
	isPostRip?: boolean;
	canStart?: boolean;
	startBlocked?: string | null;
	episodeRow?: EpisodeStatus | null;
	previouslyRipped?: boolean;
	fromIso?: boolean;
	titlesFailed?: boolean;
	retryPending?: boolean;
	wholeDiscOffered?: boolean;
	ejects?: boolean;
	bannerActions?: ReviewBannerAction[];
}

function row(state: EpisodeState): EpisodeStatus {
	return { state, source: null, total: null, unmatched: null };
}

// A job whose status offers every admin action at once.
function jobWith(flags: Partial<JobView['actions']>): JobView {
	return createJob({
		actions: {
			can_resolve: false,
			can_apply: false,
			can_abandon: false,
			can_cancel_transcode: false,
			can_delete: false,
			...flags
		}
	});
}

function setup(options: Options = {}) {
	const sections = new ReviewSections();
	const actions = new DiscReviewJobActions({ dismiss: vi.fn(), refresh: vi.fn() });
	const onapplysession = vi.fn();
	const oncancel = vi.fn();
	const onstartrip = vi.fn();
	const onretrytitles = vi.fn();
	const onripwholedisc = vi.fn();
	renderComponent(DiscReviewActions, {
		job: options.job ?? createJob({ id: 'job_7', actions: actionsFor('ripping') }),
		sections,
		actions,
		isVideo: options.isVideo ?? false,
		isMusic: options.isMusic ?? false,
		hasTitles: options.hasTitles ?? options.isVideo ?? options.isMusic ?? false,
		isPostRip: options.isPostRip ?? false,
		canStart: options.canStart ?? false,
		startBlocked: options.startBlocked ?? null,
		episodeRow: options.episodeRow ?? null,
		previouslyRipped: options.previouslyRipped ?? false,
		fromIso: options.fromIso ?? false,
		titlesFailed: options.titlesFailed ?? false,
		retryPending: options.retryPending ?? false,
		wholeDiscOffered: options.wholeDiscOffered ?? false,
		ejects: options.ejects ?? false,
		bannerActions: options.bannerActions ?? [],
		onapplysession,
		oncancel,
		onstartrip,
		onretrytitles,
		onripwholedisc
	});
	return { sections, actions, onapplysession, oncancel, onstartrip, onretrytitles, onripwholedisc };
}

const btn = (name: string) => screen.getByRole('button', { name });
const maybeBtn = (name: string) => screen.queryByRole('button', { name });

beforeEach(async () => {
	await setRole('admin');
});

afterEach(() => {
	cleanup();
	vi.clearAllMocks();
});

describe('DiscReviewActions: Info', () => {
	it('toggles the info section, and aria-pressed follows it', async () => {
		const { sections } = setup();
		expect(btn('Info')).toHaveAttribute('aria-pressed', 'false');
		await fireEvent.click(btn('Info'));
		expect(sections.isOpen('info')).toBe(true);
		await waitFor(() => expect(btn('Info')).toHaveAttribute('aria-pressed', 'true'));
		await fireEvent.click(btn('Info'));
		expect(sections.isOpen('info')).toBe(false);
	});
});

describe('DiscReviewActions: Search', () => {
	it('toggles the title section for a video disc', async () => {
		const { sections } = setup({ isVideo: true });
		await fireEvent.click(btn('Search'));
		expect(sections.isOpen('title')).toBe(true);
		await waitFor(() => expect(btn('Search')).toHaveAttribute('aria-pressed', 'true'));
	});

	it('toggles the music section for a music disc', async () => {
		const { sections } = setup({ isMusic: true });
		await fireEvent.click(btn('Search'));
		expect(sections.isOpen('music')).toBe(true);
		await waitFor(() => expect(btn('Search')).toHaveAttribute('aria-pressed', 'true'));
	});

	it('shows no Search for a data disc', () => {
		setup();
		expect(maybeBtn('Search')).toBeNull();
	});
});

describe('DiscReviewActions: Titles', () => {
	it('toggles the titles section for a video disc, after Search', async () => {
		const { sections } = setup({ isVideo: true });
		const labels = screen.getAllByRole('button').map((b) => b.textContent?.trim());
		expect(labels.indexOf('Titles')).toBe(labels.indexOf('Search') + 1);
		expect(btn('Titles')).toHaveAttribute('aria-pressed', 'false');
		await fireEvent.click(btn('Titles'));
		expect(sections.isOpen('titles')).toBe(true);
		await waitFor(() => expect(btn('Titles')).toHaveAttribute('aria-pressed', 'true'));
	});

	it('shows Titles for a music disc, and for a data disc only when it has titles', () => {
		setup({ isMusic: true });
		expect(btn('Titles')).toBeInTheDocument();
		cleanup();
		setup({ hasTitles: true });
		expect(btn('Titles')).toBeInTheDocument();
		cleanup();
		setup();
		expect(maybeBtn('Titles')).toBeNull();
	});
});

describe('DiscReviewActions: Episodes', () => {
	it('is hidden for a null row', () => {
		setup({ episodeRow: null });
		expect(maybeBtn('Episodes')).toBeNull();
	});

	it('is hidden for a matched row while the section is closed', () => {
		setup({ episodeRow: row('matched') });
		expect(maybeBtn('Episodes')).toBeNull();
	});

	it('is shown for a matched row while the section is open', async () => {
		const { sections } = setup({ episodeRow: row('matched') });
		sections.open('episodes');
		await tick();
		expect(btn('Episodes')).toHaveAttribute('aria-pressed', 'true');
	});

	it.each(['waiting', 'matching', 'guess', 'attention'] as EpisodeState[])('is shown for a %s row', (state) => {
		setup({ episodeRow: row(state) });
		expect(btn('Episodes')).toBeInTheDocument();
	});

	it('toggles the episodes section', async () => {
		const { sections } = setup({ episodeRow: row('attention') });
		await fireEvent.click(btn('Episodes'));
		expect(sections.isOpen('episodes')).toBe(true);
	});
});

describe('DiscReviewActions: Apply session', () => {
	it('is shown to an admin when the job can be applied', () => {
		setup({ job: jobWith({ can_apply: true }) });
		expect(btn('Apply session')).toBeInTheDocument();
	});

	it('is hidden when the job cannot be applied', () => {
		setup({ job: jobWith({}) });
		expect(maybeBtn('Apply session')).toBeNull();
	});

	it('uses the action class before the rip is done', () => {
		setup({ job: jobWith({ can_apply: true }) });
		expect(btn('Apply session')).toHaveClass('disc-review-widget-action-btn');
	});

	it('reads "Apply session & transcode" with the success class post-rip', () => {
		setup({ job: jobWith({ can_apply: true }), isPostRip: true });
		const button = btn('Apply session & transcode');
		expect(button).toHaveClass('btn', 'btn-success');
		expect(button).not.toHaveClass('disc-review-widget-action-btn');
	});

	it('calls onapplysession', async () => {
		const { onapplysession } = setup({ job: jobWith({ can_apply: true }) });
		await fireEvent.click(btn('Apply session'));
		expect(onapplysession).toHaveBeenCalledTimes(1);
	});
});

describe('DiscReviewActions: View details', () => {
	it('links to the job page', () => {
		setup();
		expect(screen.getByRole('link', { name: 'View details' })).toHaveAttribute('href', '/jobs/job_7');
	});
});

describe('DiscReviewActions: Cancel', () => {
	it('is shown to an admin when the job can be abandoned', () => {
		setup({ job: jobWith({ can_abandon: true }) });
		expect(btn('Cancel')).toBeInTheDocument();
	});

	it('is hidden when the job cannot be abandoned', () => {
		setup({ job: jobWith({}) });
		expect(maybeBtn('Cancel')).toBeNull();
	});

	it('reads "Cancelling..." and is disabled while cancelling', async () => {
		const { actions } = setup({ job: jobWith({ can_abandon: true }) });
		actions.cancelling = true;
		await tick();
		expect(btn('Cancelling...')).toBeDisabled();
	});

	it('reads "Abandon" for a previously ripped disc', () => {
		setup({ job: jobWith({ can_abandon: true }), previouslyRipped: true });
		expect(btn('Abandon')).toBeInTheDocument();
		expect(maybeBtn('Cancel')).toBeNull();
	});

	it('carries the ISO title when the disc is an ISO rip', () => {
		setup({ job: jobWith({ can_abandon: true }), fromIso: true });
		expect(btn('Cancel')).toHaveAttribute('title', 'Cancel the rip and remove the virtual drive');
	});

	it('has no title when the disc is not an ISO rip', () => {
		setup({ job: jobWith({ can_abandon: true }) });
		expect(btn('Cancel')).not.toHaveAttribute('title');
	});

	it('calls oncancel', async () => {
		const { oncancel } = setup({ job: jobWith({ can_abandon: true }) });
		await fireEvent.click(btn('Cancel'));
		expect(oncancel).toHaveBeenCalledTimes(1);
	});
});

describe('DiscReviewActions: Delete', () => {
	it('is shown to an admin when the job can be deleted', () => {
		setup({ job: jobWith({ can_delete: true }) });
		expect(btn('Delete')).toBeInTheDocument();
	});

	it('is hidden when the job cannot be deleted', () => {
		setup({ job: jobWith({}) });
		expect(maybeBtn('Delete')).toBeNull();
	});

	it('asks for the delete confirmation', async () => {
		const { actions } = setup({ job: jobWith({ can_delete: true }) });
		await fireEvent.click(btn('Delete'));
		expect(actions.confirmDelete).toBe(true);
	});

	it('reads "Deleting..." and is disabled while deleting', async () => {
		const { actions } = setup({ job: jobWith({ can_delete: true }) });
		actions.deleting = true;
		await tick();
		expect(btn('Deleting...')).toBeDisabled();
	});
});

describe('DiscReviewActions: Start rip', () => {
	it('is hidden when the rip cannot be started', () => {
		setup({ canStart: false });
		expect(maybeBtn('Start rip')).toBeNull();
	});

	it('reads "Start rip" with its title, and calls onstartrip', async () => {
		const { onstartrip } = setup({ canStart: true });
		const button = btn('Start rip');
		expect(button).toHaveAttribute('title', 'Save the metadata and start ripping this disc');
		await fireEvent.click(button);
		expect(onstartrip).toHaveBeenCalledTimes(1);
	});

	it('reads "Rip again" with its title for a previously ripped disc', () => {
		setup({ canStart: true, previouslyRipped: true });
		expect(btn('Rip again')).toHaveAttribute('title', 'Rip this disc again');
	});

	it('reads "Starting..." and is disabled while starting', async () => {
		const { actions } = setup({ canStart: true });
		actions.starting = true;
		await tick();
		expect(btn('Starting...')).toBeDisabled();
	});
});

describe('DiscReviewActions: Start on an already ripped disc', () => {
	const ripped = () =>
		createJob({ status: 'ripped_awaiting_identify', actions: actionsFor('ripped_awaiting_identify') });

	it('reads "Start" with its title on an already ripped disc, and calls onstartrip', async () => {
		const { onstartrip } = setup({ job: ripped(), canStart: true });
		expect(maybeBtn('Start rip')).toBeNull();
		const button = btn('Start');
		expect(button).toHaveAttribute('title', 'Save the identity and send the ripped files on to their session');
		await fireEvent.click(button);
		expect(onstartrip).toHaveBeenCalledTimes(1);
	});

	it('reads "Starting..." and is disabled while starting', async () => {
		const { actions } = setup({ job: ripped(), canStart: true });
		actions.starting = true;
		await tick();
		expect(btn('Starting...')).toBeDisabled();
	});
});

describe('DiscReviewActions: a non-admin', () => {
	it('sees none of the admin buttons', async () => {
		await setRole('viewer');
		setup({
			job: jobWith({ can_apply: true, can_abandon: true, can_delete: true }),
			canStart: true
		});
		expect(maybeBtn('Apply session')).toBeNull();
		expect(maybeBtn('Cancel')).toBeNull();
		expect(maybeBtn('Delete')).toBeNull();
		expect(maybeBtn('Start rip')).toBeNull();
		expect(btn('Info')).toBeInTheDocument();
	});
});

describe('DiscReviewActions: Start rip while MakeMKV has not read the titles', () => {
	it('disables Start and says why in its title', () => {
		setup({ canStart: true, startBlocked: 'Waiting for MakeMKV to read the disc' });
		const button = btn('Start rip');
		expect(button).toBeDisabled();
		expect(button).toHaveAttribute('title', 'Waiting for MakeMKV to read the disc');
	});
});

describe('DiscReviewActions: a failed MakeMKV title read', () => {
	it('swaps Start for Retry title read, which calls onretrytitles', async () => {
		const { onretrytitles } = setup({ canStart: true, titlesFailed: true });
		expect(maybeBtn('Start rip')).toBeNull();
		const retry = btn('Retry title read');
		expect(retry).toBeEnabled();
		expect(retry).toHaveAttribute('title', "Read this disc's titles with MakeMKV again");
		await fireEvent.click(retry);
		expect(onretrytitles).toHaveBeenCalledTimes(1);
	});

	it('reads "Retrying..." and is disabled while the request runs', async () => {
		const { actions } = setup({ canStart: true, titlesFailed: true });
		actions.retryingTitles = true;
		await tick();
		expect(btn('Retrying...')).toBeDisabled();
	});

	it('reads "Retry pending..." and is disabled while the read runs', () => {
		setup({ canStart: true, retryPending: true });
		expect(btn('Retry pending...')).toBeDisabled();
		expect(maybeBtn('Start rip')).toBeNull();
	});

	it('offers the whole-disc copies at the review gate, each calling onripwholedisc', async () => {
		const { onripwholedisc } = setup({ canStart: true, titlesFailed: true, wholeDiscOffered: true });
		await fireEvent.click(btn('Rip as data disc'));
		expect(onripwholedisc).toHaveBeenLastCalledWith('data');
		await fireEvent.click(btn('ISO dump'));
		expect(onripwholedisc).toHaveBeenLastCalledWith('iso');
	});

	it('disables the whole-disc copies while a rip starts', async () => {
		const { actions } = setup({ canStart: true, titlesFailed: true, wholeDiscOffered: true });
		actions.starting = true;
		await tick();
		expect(btn('Rip as data disc')).toBeDisabled();
		expect(btn('ISO dump')).toBeDisabled();
	});

	it('disables Retry while a whole-disc copy starts, so the two cannot race for the drive', async () => {
		const { actions } = setup({ canStart: true, titlesFailed: true, wholeDiscOffered: true });
		expect(btn('Retry title read')).toBeEnabled();
		actions.starting = true;
		await tick();
		expect(btn('Retry title read')).toBeDisabled();
	});

	it('disables the whole-disc copies while a retry runs, so the two cannot race for the drive', async () => {
		const { actions } = setup({ canStart: true, titlesFailed: true, wholeDiscOffered: true });
		actions.retryingTitles = true;
		await tick();
		expect(btn('Rip as data disc')).toBeDisabled();
		expect(btn('ISO dump')).toBeDisabled();
	});

	it('leaves the whole-disc copies out when they are not offered', () => {
		setup({ canStart: true, titlesFailed: true });
		expect(maybeBtn('Rip as data disc')).toBeNull();
		expect(maybeBtn('ISO dump')).toBeNull();
	});

	it('shows none of them to a non-admin', async () => {
		await setRole('viewer');
		setup({ canStart: true, titlesFailed: true, wholeDiscOffered: true });
		expect(maybeBtn('Retry title read')).toBeNull();
		expect(maybeBtn('Rip as data disc')).toBeNull();
	});

	it('names Cancel Eject, with its title, and calls oncancel', async () => {
		const { oncancel } = setup({ job: jobWith({ can_abandon: true }), ejects: true, previouslyRipped: true });
		const eject = btn('Eject');
		expect(eject).toHaveAttribute('title', 'Eject the disc and end this job');
		await fireEvent.click(eject);
		expect(oncancel).toHaveBeenCalledTimes(1);
	});

	it('reads "Ejecting..." while the abandon runs', async () => {
		const { actions } = setup({ job: jobWith({ can_abandon: true }), ejects: true });
		actions.cancelling = true;
		await tick();
		expect(btn('Ejecting...')).toBeDisabled();
	});
});

describe('DiscReviewActions: the banner takes a button', () => {
	it('leaves Start rip out of the row when the banner carries start', () => {
		setup({ canStart: true, bannerActions: ['start'] });
		expect(maybeBtn('Start rip')).toBeNull();
		expect(screen.getByRole('button', { name: 'Info' })).toBeInTheDocument();
	});

	it('leaves Cancel out of the row when the banner carries abandon', () => {
		setup({
			job: jobWith({ can_abandon: true, can_apply: true }),
			canStart: true,
			bannerActions: ['start', 'abandon']
		});
		expect(maybeBtn('Cancel')).toBeNull();
		expect(maybeBtn('Start rip')).toBeNull();
		expect(btn('Apply session')).toBeInTheDocument();
	});

	it('leaves Apply session out of the row when the banner carries apply-session', () => {
		setup({ job: jobWith({ can_apply: true, can_abandon: true }), isPostRip: true, bannerActions: ['apply-session'] });
		expect(maybeBtn('Apply session & transcode')).toBeNull();
		expect(btn('Cancel')).toBeInTheDocument();
	});
});
