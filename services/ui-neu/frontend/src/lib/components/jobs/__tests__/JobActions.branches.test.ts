import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { tick } from 'svelte';
import { renderComponent, screen, fireEvent, cleanup, within } from '$lib/testing/render';
import type { JobStatus, JobView } from '$lib/types/api.gen';
import JobActions from '../JobActions.svelte';
import { createJob } from '../../../__fixtures__/job';
import { setRemoveRawOnAbandon, setRemoveRawOnDelete } from '$lib/stores/config';

// Behaviour pins for JobActions, beside JobActions.test.ts, written before
// its three handlers share one helper. Abandon and Delete ask first through
// the shared ConfirmDialog. Every branch is reachable from the
// rendered component, so nothing is left unpinned.

vi.mock('$lib/api/jobs', () => ({
	abandonJob: vi.fn(() => Promise.resolve()),
	deleteJob: vi.fn(() => Promise.resolve()),
	ripAgain: vi.fn(() => Promise.resolve({ started_job_id: null, armed: true }))
}));

vi.mock('$lib/api/identity', () => ({
	reidentifyJob: vi.fn(() => Promise.resolve({}))
}));

import { abandonJob, deleteJob, ripAgain } from '$lib/api/jobs';
import { reidentifyJob } from '$lib/api/identity';
const mockReidentify = vi.mocked(reidentifyJob);
const mockAbandon = vi.mocked(abandonJob);
const mockDelete = vi.mocked(deleteJob);
const mockRipAgain = vi.mocked(ripAgain);

// The raw-files settings are module-level store state: each test starts with
// both unknown, whatever an earlier test set.
beforeEach(() => {
	setRemoveRawOnDelete(null);
	setRemoveRawOnAbandon(null);
});

const ALL_STATUSES: JobStatus[] = [
	'created',
	'awaiting_user_id',
	'identified',
	'ripping',
	'ripped',
	'ripped_partial',
	'awaiting_review',
	'ripped_awaiting_identify',
	'abandoned',
	'failed'
];
const RIP_AGAIN_STATUSES: JobStatus[] = ['ripped', 'ripped_partial', 'ripped_awaiting_identify'];

// A ripped job that offers all four buttons.
function allButtonsJob(overrides: Partial<JobView> = {}): JobView {
	const base = createJob({ status: 'ripped', ...overrides });
	return { ...base, actions: { ...base.actions, can_abandon: true, can_delete: true } };
}

function deferred<T = void>() {
	let resolve!: (value: T) => void;
	let reject!: (reason: unknown) => void;
	const promise = new Promise<T>((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

// Let pending promise callbacks and Svelte's DOM update run.
async function flush() {
	await vi.advanceTimersByTimeAsync(0);
	await tick();
}

const feedbackEl = () => document.querySelector('.job-actions-feedback');
const btn = (name: string | RegExp) => screen.getByRole('button', { name });
const allButtons = () => screen.getAllByRole('button') as HTMLButtonElement[];

type Case = {
	name: string;
	label: string;
	busy: string;
	icon: string;
	click: string;
	api: typeof mockAbandon | typeof mockDelete | typeof mockRipAgain | typeof mockReidentify;
	success: string;
	fallback: string;
	confirmText: ((label: string) => string) | null;
};

const CASES: Case[] = [
	{
		name: 'abandon',
		label: 'Abandon',
		busy: 'Abandoning...',
		icon: 'ban',
		click: 'Abandon',
		api: mockAbandon,
		success: 'Job abandoned',
		fallback: 'Failed to abandon',
		confirmText: (l) =>
			`Abandon job "${l}"? Any partial rip in the raw folder is removed too, unless Settings > Ripping > Raw files says to keep it.`
	},
	{
		name: 'rip again',
		label: 'Rip again',
		busy: 'Working...',
		icon: 'rip',
		click: 'Rip again',
		api: mockRipAgain,
		success: 'The next time this disc goes in, ARM rips it again',
		fallback: 'Failed to rip again',
		confirmText: null
	},
	{
		name: 'delete',
		label: 'Delete',
		busy: 'Deleting...',
		icon: 'trash',
		click: 'Delete',
		api: mockDelete,
		success: 'Job deleted',
		fallback: 'Failed to delete',
		// The raw-files setting is not hydrated here, so the dialog words it
		// conditionally; the on/off wording is pinned further down.
		confirmText: (l) =>
			`Delete job "${l}"? The raw rip folder is removed too, unless Settings > Ripping > Raw files says to keep it. This cannot be undone.`
	},
	{
		name: 're-identify',
		label: 'Re-identify',
		busy: 'Re-identifying...',
		icon: 'refresh',
		click: 'Re-identify',
		api: mockReidentify,
		success: 'Identified again',
		fallback: 'Failed to re-identify',
		confirmText: (l) =>
			`Identify "${l}" again from its disc scan? Titles, episodes and roles you set yourself stay unless you discard them.`
	}
];

const dialog = () => screen.queryByRole('dialog');

// Clicks the action's button and, for a destructive one, its dialog's
// confirm button.
async function runCase(c: Case) {
	await fireEvent.click(btn(c.click));
	await flush();
	if (c.confirmText) {
		await fireEvent.click(within(dialog()!).getByRole('button', { name: c.label }));
		await flush();
	}
}

describe('JobActions branches', () => {
	beforeEach(() => {
		vi.useFakeTimers();
	});

	afterEach(() => {
		cleanup();
		vi.clearAllMocks();
		mockAbandon.mockImplementation(() => Promise.resolve(createJob()));
		mockDelete.mockImplementation(() => Promise.resolve());
		mockRipAgain.mockImplementation(() => Promise.resolve({ started_job_id: null, armed: true }));
		mockReidentify.mockImplementation(() => Promise.resolve({}));
		vi.useRealTimers();
	});

	describe.each(CASES)('$name', (c) => {
		it('asks the confirm text with the job title', async () => {
			renderComponent(JobActions, { props: { job: allButtonsJob({ title: 'Alien' }) } });
			await fireEvent.click(btn(c.click));
			await flush();
			if (c.confirmText) {
				expect(dialog()).toHaveTextContent(c.confirmText('Alien'));
				expect(c.api).not.toHaveBeenCalled();
			} else {
				expect(dialog()).toBeNull();
			}
		});

		it('asks the confirm text with the job id when the job has no title', async () => {
			renderComponent(JobActions, { props: { job: allButtonsJob({ id: 'job_77', title: '' }) } });
			await fireEvent.click(btn(c.click));
			await flush();
			if (c.confirmText) {
				expect(dialog()).toHaveTextContent(c.confirmText('job_77'));
			} else {
				expect(dialog()).toBeNull();
			}
		});

		it('shows its busy label and disables every button while in flight', async () => {
			const pending = deferred<never>();
			c.api.mockImplementationOnce(() => pending.promise as never);
			renderComponent(JobActions, { props: { job: allButtonsJob() } });
			await runCase(c);
			expect(btn(c.busy)).toBeInTheDocument();
			expect(allButtons()).toHaveLength(4);
			expect(allButtons().every((b) => b.disabled)).toBe(true);
			expect(feedbackEl()).toBeNull();
			pending.resolve(undefined as never);
			await flush();
			expect(screen.queryByRole('button', { name: c.busy })).toBeNull();
			expect(allButtons().every((b) => !b.disabled)).toBe(true);
		});

		it('spins the loader on its own button while in flight and keeps the other icons', async () => {
			const pending = deferred<never>();
			c.api.mockImplementationOnce(() => pending.promise as never);
			renderComponent(JobActions, { props: { job: allButtonsJob() } });
			expect(btn(c.click).querySelector('svg')).toHaveAttribute('data-icon', c.icon);
			expect(btn(c.click).querySelector('svg')).toHaveClass('h-4.5', 'w-4.5');
			await runCase(c);
			const busy = btn(c.busy).querySelector('svg')!;
			expect(busy).toHaveAttribute('data-icon', 'loader');
			expect(busy).toHaveClass('spin', 'h-4.5', 'w-4.5');
			const idle = allButtons().filter((b) => b !== btn(c.busy));
			expect(idle.map((b) => b.querySelector('svg')?.getAttribute('data-icon'))).not.toContain('loader');
			pending.resolve(undefined as never);
			await flush();
			expect(btn(c.click).querySelector('svg')).toHaveAttribute('data-icon', c.icon);
		});

		it('shows a success line and calls onaction once', async () => {
			const onaction = vi.fn();
			renderComponent(JobActions, { props: { job: allButtonsJob(), onaction } });
			await runCase(c);
			expect(feedbackEl()).toHaveTextContent(c.success);
			expect(feedbackEl()).toHaveAttribute('data-tone', 'success');
			expect(onaction).toHaveBeenCalledTimes(1);
			expect(allButtons().every((b) => !b.disabled)).toBe(true);
		});

		it('succeeds without an onaction', async () => {
			renderComponent(JobActions, { props: { job: allButtonsJob() } });
			await runCase(c);
			expect(feedbackEl()).toHaveAttribute('data-tone', 'success');
			expect(feedbackEl()).toHaveTextContent(c.success);
		});

		it("shows the Error's message on failure", async () => {
			const onaction = vi.fn();
			c.api.mockRejectedValueOnce(new Error('boom'));
			renderComponent(JobActions, { props: { job: allButtonsJob(), onaction } });
			await runCase(c);
			expect(feedbackEl()).toHaveTextContent('boom');
			expect(feedbackEl()).toHaveAttribute('data-tone', 'error');
			expect(onaction).not.toHaveBeenCalled();
			expect(screen.queryByRole('button', { name: c.busy })).toBeNull();
			expect(allButtons().every((b) => !b.disabled)).toBe(true);
		});

		it('shows the fallback message when a non-Error is thrown', async () => {
			const onaction = vi.fn();
			c.api.mockRejectedValueOnce('nope');
			renderComponent(JobActions, { props: { job: allButtonsJob(), onaction } });
			await runCase(c);
			expect(feedbackEl()).toHaveTextContent(c.fallback);
			expect(feedbackEl()).toHaveAttribute('data-tone', 'error');
			expect(onaction).not.toHaveBeenCalled();
			expect(allButtons().every((b) => !b.disabled)).toBe(true);
		});

		it('clears a success line 3000 ms after it settles', async () => {
			renderComponent(JobActions, { props: { job: allButtonsJob() } });
			await runCase(c);
			expect(feedbackEl()).not.toBeNull();
			await vi.advanceTimersByTimeAsync(2999);
			await tick();
			expect(feedbackEl()).not.toBeNull();
			await vi.advanceTimersByTimeAsync(1);
			await tick();
			expect(feedbackEl()).toBeNull();
		});

		it('clears an error line 3000 ms after it settles', async () => {
			c.api.mockRejectedValueOnce(new Error('boom'));
			renderComponent(JobActions, { props: { job: allButtonsJob() } });
			await runCase(c);
			expect(feedbackEl()).toHaveTextContent('boom');
			await vi.advanceTimersByTimeAsync(2999);
			await tick();
			expect(feedbackEl()).not.toBeNull();
			await vi.advanceTimersByTimeAsync(1);
			await tick();
			expect(feedbackEl()).toBeNull();
		});

		it('clears an earlier line when it starts', async () => {
			// Put an error line up with a different action, then start this one.
			const other = CASES.find((o) => o.name !== c.name)!;
			other.api.mockRejectedValueOnce(new Error('earlier'));
			const pending = deferred<never>();
			c.api.mockImplementationOnce(() => pending.promise as never);
			renderComponent(JobActions, { props: { job: allButtonsJob() } });
			await runCase(other);
			expect(feedbackEl()).toHaveTextContent('earlier');
			await runCase(c);
			expect(feedbackEl()).toBeNull();
			pending.resolve(undefined as never);
			await flush();
		});
	});

	describe.each(CASES.filter((c) => c.confirmText))('$name declined', (c) => {
		it('sends nothing, keeps its label and shows no feedback', async () => {
			renderComponent(JobActions, { props: { job: allButtonsJob() } });
			await fireEvent.click(btn(c.click));
			await flush();
			await fireEvent.click(within(dialog()!).getByRole('button', { name: 'Cancel' }));
			await flush();
			expect(dialog()).toBeNull();
			expect(c.api).not.toHaveBeenCalled();
			expect(btn(c.label)).toBeInTheDocument();
			expect(allButtons().every((b) => !b.disabled)).toBe(true);
			expect(feedbackEl()).toBeNull();
		});
	});

	describe('rip again', () => {
		it('says it started the held copy when started_job_id is set', async () => {
			mockRipAgain.mockResolvedValueOnce({ started_job_id: 'job_new', armed: false });
			const onaction = vi.fn();
			renderComponent(JobActions, { props: { job: allButtonsJob(), onaction } });
			await fireEvent.click(btn('Rip again'));
			await flush();
			expect(feedbackEl()).toHaveTextContent('Started ripping the copy waiting in the drive');
			expect(feedbackEl()).toHaveAttribute('data-tone', 'success');
			expect(onaction).toHaveBeenCalledTimes(1);
		});
	});

	describe('delete with ondelete', () => {
		it('calls ondelete only, shows no line and clears the busy label', async () => {
			const ondelete = vi.fn();
			const onaction = vi.fn();
			const pending = deferred();
			mockDelete.mockImplementationOnce(() => pending.promise);
			renderComponent(JobActions, { props: { job: allButtonsJob(), ondelete, onaction } });
			await runCase(CASES[2]);
			expect(btn('Deleting...')).toBeInTheDocument();
			pending.resolve();
			await flush();
			expect(ondelete).toHaveBeenCalledTimes(1);
			expect(onaction).not.toHaveBeenCalled();
			expect(feedbackEl()).toBeNull();
			expect(btn('Delete')).toBeInTheDocument();
			expect(allButtons().every((b) => !b.disabled)).toBe(true);
		});

		it("shows the Error's message when ondelete throws", async () => {
			const onaction = vi.fn();
			const ondelete = vi.fn(() => {
				throw new Error('ondelete failed');
			});
			renderComponent(JobActions, { props: { job: allButtonsJob(), ondelete, onaction } });
			await runCase(CASES[2]);
			expect(feedbackEl()).toHaveTextContent('ondelete failed');
			expect(feedbackEl()).toHaveAttribute('data-tone', 'error');
			expect(onaction).not.toHaveBeenCalled();
			expect(allButtons().every((b) => !b.disabled)).toBe(true);
		});
	});

	describe('shared clear timer', () => {
		it("keeps a later action's line up for its own 3 seconds", async () => {
			mockAbandon.mockRejectedValueOnce(new Error('first failed'));
			renderComponent(JobActions, { props: { job: allButtonsJob() } });
			await runCase(CASES[0]);
			expect(feedbackEl()).toHaveTextContent('first failed');

			await vi.advanceTimersByTimeAsync(2000);
			await fireEvent.click(btn('Rip again'));
			await flush();
			expect(feedbackEl()).toHaveTextContent('The next time this disc goes in, ARM rips it again');

			await vi.advanceTimersByTimeAsync(2999);
			await tick();
			expect(feedbackEl()).toHaveTextContent('The next time this disc goes in, ARM rips it again');
			await vi.advanceTimersByTimeAsync(1);
			await tick();
			expect(feedbackEl()).toBeNull();
		});

		it('cancels the pending clear when it unmounts', async () => {
			mockAbandon.mockRejectedValueOnce(new Error('first failed'));
			const { unmount } = renderComponent(JobActions, { props: { job: allButtonsJob() } });
			await fireEvent.click(btn('Abandon'));
			await flush();
			unmount();
			expect(vi.getTimerCount()).toBe(0);
		});
	});

	describe('gating', () => {
		it.each(ALL_STATUSES)('offers Rip again for %s only when it is a ripped status', (status) => {
			renderComponent(JobActions, { props: { job: createJob({ status }) } });
			const shown = screen.queryByRole('button', { name: 'Rip again' }) !== null;
			expect(shown).toBe(RIP_AGAIN_STATUSES.includes(status));
		});

		it.each(ALL_STATUSES)('offers Re-identify for %s only while the job is in play', (status) => {
			renderComponent(JobActions, { props: { job: createJob({ status }) } });
			const shown = screen.queryByRole('button', { name: 'Re-identify' }) !== null;
			expect(shown).toBe(status !== 'abandoned' && status !== 'failed');
		});

		it('disables Re-identify while the disc rips and says why', () => {
			renderComponent(JobActions, { props: { job: createJob({ status: 'ripping' }) } });
			const button = btn('Re-identify') as HTMLButtonElement;
			expect(button.disabled).toBe(true);
			expect(button).toHaveAttribute('title', 'Not while the disc is ripping');
		});

		it('renders nothing when no action is offered', () => {
			const base = createJob({ status: 'failed' });
			const job = {
				...base,
				actions: { ...base.actions, can_abandon: false, can_delete: false }
			};
			const { container } = renderComponent(JobActions, { props: { job } });
			expect(screen.queryAllByRole('button')).toHaveLength(0);
			expect(container.querySelector('.job-actions-row')).toBeNull();
		});
	});
});

describe('JobActions abandon confirm and the raw-files setting', () => {
	afterEach(() => {
		cleanup();
	});

	it.each([
		[true, 'Any partial rip in the raw folder is removed too (Settings > Ripping > Raw files).'],
		[false, 'Any partial rip in the raw folder is kept (Settings > Ripping > Raw files).']
	])('remove_raw_on_abandon=%s says what happens to any partial rip', async (removeRaw, note) => {
		setRemoveRawOnAbandon(removeRaw);
		renderComponent(JobActions, { props: { job: allButtonsJob({ title: 'Alien' }) } });
		await fireEvent.click(btn('Abandon'));
		await tick();
		expect(dialog()).toHaveTextContent(`Abandon job "Alien"? ${note}`);
		await fireEvent.click(within(dialog()!).getByRole('button', { name: 'Abandon' }));
		expect(mockAbandon).toHaveBeenLastCalledWith(expect.any(String), removeRaw);
	});
});

describe('JobActions delete confirm and the raw-files setting', () => {
	afterEach(() => {
		cleanup();
	});

	it.each([
		[true, 'The raw rip folder is removed too (Settings > Ripping > Raw files).'],
		[false, 'The raw rip folder is kept (Settings > Ripping > Raw files).']
	])('remove_raw_on_delete=%s says what happens to the raw rip folder', async (removeRaw, note) => {
		setRemoveRawOnDelete(removeRaw);
		renderComponent(JobActions, { props: { job: allButtonsJob({ title: 'Alien' }) } });
		await fireEvent.click(btn('Delete'));
		await tick();
		expect(dialog()).toHaveTextContent(`Delete job "Alien"? ${note} This cannot be undone.`);
		await fireEvent.click(within(dialog()!).getByRole('button', { name: 'Delete' }));
		expect(mockDelete).toHaveBeenLastCalledWith(expect.any(String), removeRaw);
	});
});

describe('JobActions re-identify option', () => {
	afterEach(() => {
		cleanup();
		vi.clearAllMocks();
	});

	async function openDialog() {
		renderComponent(JobActions, { props: { job: createJob({ id: 'job_9', status: 'awaiting_review' }) } });
		await fireEvent.click(btn('Re-identify'));
	}

	it('keeps the operator edits unless "Discard my edits" is ticked', async () => {
		await openDialog();
		const box = within(dialog()!).getByRole('checkbox', { name: 'Discard my edits' }) as HTMLInputElement;
		expect(box.checked).toBe(false);
		await fireEvent.click(within(dialog()!).getByRole('button', { name: 'Re-identify' }));
		expect(mockReidentify).toHaveBeenCalledWith('job_9', false);
	});

	it('posts discard_manual when the box is ticked, and a reopened dialog starts unticked', async () => {
		await openDialog();
		await fireEvent.click(within(dialog()!).getByRole('checkbox', { name: 'Discard my edits' }));
		await fireEvent.click(within(dialog()!).getByRole('button', { name: 'Re-identify' }));
		expect(mockReidentify).toHaveBeenCalledWith('job_9', true);
		await fireEvent.click(btn('Re-identify'));
		expect((within(dialog()!).getByRole('checkbox') as HTMLInputElement).checked).toBe(false);
	});

	it('shows the backend detail when re-identify is refused', async () => {
		mockReidentify.mockRejectedValueOnce(new Error('job job_9 is ripping'));
		await openDialog();
		await fireEvent.click(within(dialog()!).getByRole('button', { name: 'Re-identify' }));
		expect(await screen.findByText('job job_9 is ripping')).toHaveAttribute('data-tone', 'error');
	});

	it('the destructive dialogs carry no option', async () => {
		renderComponent(JobActions, { props: { job: allButtonsJob() } });
		await fireEvent.click(btn('Delete'));
		expect(within(dialog()!).queryByRole('checkbox')).toBeNull();
	});
});
