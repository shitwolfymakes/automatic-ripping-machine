// The review card of a disc that holds the film more than once: MakeMKV's title read, the versions
// row, and the choice. Fakes the API; the detail the card loads is set per test.
// Open arm the coverage tool reports that is Svelte's: the failure alert's
// `{titlesRead.message ?? '...'}` compiles to a further `?? ''` that never runs.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor, within } from '$lib/testing/render';
import DiscReviewWidget from '../DiscReviewWidget.svelte';
import { bladeRunnerDetail } from '../../../__fixtures__/version-sets';
import { plan } from '../../../__fixtures__/job';
import { abandonJob, fetchJob, patchJob, retryTitlesRead, ripWholeDisc, startWaitingJob } from '$lib/api/jobs';
import { ApiError } from '$lib/api/client';
import type { JobDetailView, TitlesReadView } from '$lib/types/api.gen';

vi.mock('$lib/stores/auth', async () => {
	const { derived, writable } = await import('svelte/store');
	const _role = writable<string | null>('admin');
	return { role: { subscribe: _role.subscribe }, isAdmin: derived(_role, (r) => r === 'admin') };
});

const server = vi.hoisted(() => ({ detail: null as unknown as JobDetailView }));

vi.mock('$lib/api/jobs', () => ({
	abandonJob: vi.fn(() => Promise.resolve({})),
	retryTitlesRead: vi.fn(() => Promise.resolve({})),
	ripWholeDisc: vi.fn(() => Promise.resolve({})),
	fetchJob: vi.fn(() => Promise.resolve(server.detail)),
	fetchNamingPreview: vi.fn(() => Promise.resolve({ items: [] })),
	patchJob: vi.fn(() => Promise.resolve({})),
	resolveJob: vi.fn(() => Promise.resolve({})),
	startWaitingJob: vi.fn(() => Promise.resolve({})),
	updateTrack: vi.fn(() => Promise.resolve({}))
}));
vi.mock('$lib/api/sessions', () => ({ fetchSessions: vi.fn(() => Promise.resolve([])) }));
vi.mock('$lib/api/iso', () => ({ cancelIsoRip: vi.fn() }));

function load(titles: TitlesReadView, over: Partial<JobDetailView['job']> = {}) {
	const detail = bladeRunnerDetail(titles);
	detail.job = { ...detail.job, ...over };
	server.detail = detail;
	return detail.job;
}

function show(job: ReturnType<typeof load>) {
	renderComponent(DiscReviewWidget, { props: { job, paused: false } });
}

beforeEach(() => vi.mocked(patchJob).mockResolvedValue({} as never));
afterEach(() => {
	cleanup();
	vi.clearAllMocks();
});

describe('DiscReviewWidget, MakeMKV still reading the titles', () => {
	it('says so in the banner and keeps Start off', async () => {
		show(load({ state: 'pending' }));
		await waitFor(() => expect(screen.getByText('Reading titles with MakeMKV')).toBeInTheDocument());
		expect(screen.getByRole('button', { name: 'Start rip' })).toBeDisabled();
		expect(screen.getByRole('button', { name: 'Start rip' })).toHaveAttribute(
			'title',
			'Waiting for MakeMKV to read the disc'
		);
		expect(screen.queryByTestId('makemkv-failure')).toBeNull();
	});

	it('turns Start on once the titles are in', async () => {
		show(load({ state: 'ready' }));
		await waitFor(() => expect(screen.getByRole('button', { name: 'Start rip' })).toBeEnabled());
		expect(screen.getByText('Ready')).toBeInTheDocument();
	});

	it('tells the titles panel the groups wait on MakeMKV, and drops the line once it is in', async () => {
		show(load({ state: 'pending' }));
		expect(await screen.findByTestId('titles-pending')).toHaveClass('alert-info');
		cleanup();
		show(load({ state: 'ready' }));
		await waitFor(() => expect(screen.getByRole('button', { name: 'Start rip' })).toBeEnabled());
		expect(screen.queryByTestId('titles-pending')).toBeNull();
	});
});

describe('DiscReviewWidget, MakeMKV could not read the disc', () => {
	it('keeps the card, shows why in the shared alert, keeps Start off and Cancel on', async () => {
		show(
			load({
				state: 'failed',
				failure: { reason: 'timed_out', detail: 'timed out', output_tail: [] },
				message: 'MakeMKV took too long to read this disc and was stopped.'
			})
		);
		const alert = await screen.findByTestId('makemkv-failure');
		expect(alert).toHaveClass('alert', 'alert-danger');
		expect(alert.querySelector('svg')).toHaveAttribute('data-icon', 'stop-octagon');
		expect(alert).toHaveTextContent('MakeMKV took too long to read this disc and was stopped.');
		expect(alert).toHaveTextContent('Retry the title read, rip the whole disc as a data disc or an ISO dump');
		// the danger banner carries the recovery buttons and Abandon (which ejects); the row has no Eject
		const banner = screen.getByRole('region', { name: 'MakeMKV cannot read this disc' });
		expect(banner).toHaveClass('banner-danger');
		expect(banner).toHaveTextContent('Clean the disc and re-identify, or abandon the job.');
		expect(screen.queryByRole('button', { name: 'Start rip' })).toBeNull();
		for (const name of ['Retry title read', 'Rip as data disc', 'ISO dump', 'Abandon']) {
			const button = screen.getByRole('button', { name });
			expect(button).toBeEnabled();
			expect(banner).toContainElement(button);
		}
		expect(screen.queryByRole('button', { name: 'Eject' })).toBeNull();
		expect(startWaitingJob).not.toHaveBeenCalled();
	});

	it('a held repeat disc it could not read is labelled for the buttons the card has', async () => {
		const job = load({ state: 'failed' });
		job.metadata_json = { ...job.metadata_json, previously_ripped: { job_id: 'job_old' } } as never;
		show(job);
		await screen.findByRole('button', { name: 'Retry title read' });
		const banner = screen.getByRole('region', { name: 'MakeMKV cannot read this disc' });
		expect(screen.queryByRole('region', { name: /Already ripped/ })).toBeNull();
		expect(screen.queryByRole('button', { name: /Rip again|Discard/ })).toBeNull();
		expect(within(banner).getByRole('button', { name: 'Abandon' })).toBeEnabled();
	});

	it('turns Retry off while a whole-disc copy is starting', async () => {
		vi.mocked(ripWholeDisc).mockReturnValueOnce(new Promise(() => {}));
		show(load({ state: 'failed' }));
		await fireEvent.click(await screen.findByRole('button', { name: 'Rip as data disc' }));
		await waitFor(() => expect(screen.getByRole('button', { name: 'Retry title read' })).toBeDisabled());
	});

	it('falls back to a plain sentence when the backend sent none', async () => {
		show(load({ state: 'failed' }));
		expect(await screen.findByTestId('makemkv-failure')).toHaveTextContent('MakeMKV could not read this disc.');
	});
});

const timedOut: TitlesReadView = {
	state: 'failed',
	failure: { reason: 'timed_out', detail: 'timed out', output_tail: [] },
	message: 'MakeMKV took too long to read this disc and was stopped.'
};

describe('DiscReviewWidget, the outcomes of a failed title read', () => {
	it('retries the read and shows the retry pending once the card reloads', async () => {
		const job = load(timedOut);
		show(job);
		const retry = await screen.findByRole('button', { name: 'Retry title read' });
		load({ state: 'pending' });
		await fireEvent.click(retry);
		expect(retryTitlesRead).toHaveBeenCalledWith(job.id);
		expect(await screen.findByRole('button', { name: 'Retry pending...' })).toBeDisabled();
		expect(screen.getByText('Reading titles with MakeMKV')).toBeInTheDocument();
		expect(screen.queryByTestId('makemkv-failure')).toBeNull();
	});

	it('refreshes the dashboard once after a retry', async () => {
		const onrefresh = vi.fn();
		renderComponent(DiscReviewWidget, { props: { job: load(timedOut), paused: false, onrefresh } });
		const retry = await screen.findByRole('button', { name: 'Retry title read' });
		load({ state: 'pending' });
		await fireEvent.click(retry);
		await screen.findByRole('button', { name: 'Retry pending...' });
		// The label flips before the card reload resolves: let the retry finish before counting.
		await new Promise((r) => setTimeout(r, 0));
		expect(onrefresh).toHaveBeenCalledTimes(1);
	});

	it('shows a read already running as pending when the backend refuses the retry', async () => {
		vi.mocked(retryTitlesRead).mockRejectedValueOnce(new ApiError(409, 'already pending', {}));
		show(load(timedOut));
		const retry = await screen.findByRole('button', { name: 'Retry title read' });
		load({ state: 'pending' });
		await fireEvent.click(retry);
		expect(await screen.findByRole('button', { name: 'Retry pending...' })).toBeDisabled();
		expect(screen.queryByText('already pending')).toBeNull();
	});

	it("shows the backend's sentence when the retry cannot run", async () => {
		vi.mocked(retryTitlesRead).mockRejectedValueOnce(new ApiError(400, 'no disc loaded in the drive', {}));
		show(load(timedOut));
		await fireEvent.click(await screen.findByRole('button', { name: 'Retry title read' }));
		expect(await screen.findByText('no disc loaded in the drive')).toBeInTheDocument();
		expect(screen.getByRole('button', { name: 'Retry title read' })).toBeEnabled();
	});

	it.each([
		['Rip as data disc', 'data'],
		['ISO dump', 'iso']
	] as const)('%s copies the whole disc', async (name, copyAs) => {
		const job = load(timedOut);
		show(job);
		await fireEvent.click(await screen.findByRole('button', { name }));
		await waitFor(() => expect(ripWholeDisc).toHaveBeenCalledWith(job.id, copyAs));
	});

	it("shows only the backend's sentence for a disc that left the drive", async () => {
		const message =
			'The disc is no longer in the drive, so MakeMKV could not read it. Put it back and retry, or eject to end this job.';
		show(
			load({
				state: 'failed',
				failure: { reason: 'no_disc', detail: 'gone', output_tail: [] },
				message
			})
		);
		const alert = await screen.findByTestId('makemkv-failure');
		expect(alert.textContent?.trim()).toBe(message);
	});

	it('offers no whole-disc copy off the review gate', async () => {
		show(load(timedOut, { status: 'awaiting_user_id' }));
		expect(await screen.findByRole('button', { name: 'Retry title read' })).toBeEnabled();
		expect(screen.queryByRole('button', { name: 'Rip as data disc' })).toBeNull();
		expect(await screen.findByTestId('makemkv-failure')).toHaveTextContent(
			'Retry the title read, or eject to end this job.'
		);
	});

	it("ejects through the banner's Abandon and its confirmation", async () => {
		const job = load(timedOut);
		show(job);
		await fireEvent.click(await screen.findByRole('button', { name: 'Abandon' }));
		const dialog = await screen.findByRole('dialog');
		expect(dialog).toHaveTextContent('Eject the disc and end this job?');
		await fireEvent.click(within(dialog).getByRole('button', { name: 'Eject' }));
		await waitFor(() => expect(abandonJob).toHaveBeenCalledWith(job.id, null));
	});
});

describe('DiscReviewWidget, versions of the film', () => {
	it('shows the Versions row with the job policy and saves a change as a job field', async () => {
		show(load({ state: 'ready' }, { tick_one_version: true }));
		expect(await screen.findByRole('radio', { name: 'One per film' })).toBeChecked();
		await fireEvent.click(screen.getByRole('radio', { name: 'Every version' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledWith('job_1', { tick_one_version: false }));
	});

	it('the Rip line saves the method for this disc and reads the new plan back before the switch comes on again', async () => {
		show(load({ state: 'ready' }, { rip_plan: plan('mkv_all') }));
		await fireEvent.click(await screen.findByRole('button', { name: 'Change how this disc rips' }));
		const loads = vi.mocked(fetchJob).mock.calls.length;
		let reloaded!: () => void;
		vi.mocked(fetchJob).mockImplementationOnce(
			() => new Promise((resolve) => (reloaded = () => resolve(server.detail)))
		);
		await fireEvent.click(screen.getByRole('radio', { name: 'Single titles' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledWith('job_1', { rip_method: 'per_title' }));
		await waitFor(() => expect(vi.mocked(fetchJob).mock.calls.length).toBe(loads + 1));
		// The reload is still out: a turn of the event loop later the switch is still off.
		await new Promise((resolve) => setTimeout(resolve, 0));
		expect(screen.getByRole('radio', { name: 'Single titles' })).toBeDisabled();
		reloaded();
		await waitFor(() => expect(screen.getByRole('radio', { name: 'Single titles' })).toBeEnabled());
	});

	it('reads the policy as text once the disc has ripped, even while it still needs a title', async () => {
		show(load({ state: 'ready' }, { status: 'ripped', metadata_json: { flags: { unidentified: true } } }));
		const row = await screen.findByTestId('versions-row');
		expect(row).toHaveTextContent('One per film');
		expect(screen.queryByRole('radiogroup', { name: 'Versions to rip' })).toBeNull();
	});

	it('shows the versions as one family line in the Titles panel, open by default for a movie at review', async () => {
		show(load({ state: 'ready' }));
		const families = await screen.findAllByTestId('title-family');
		expect(families[0]).toHaveTextContent('5 other versions of the film');
		expect(screen.queryByText('00334.mpls:2')).toBeNull();
	});
});
