import { describe, it, expect, vi, beforeEach } from 'vitest';

const abandonJobMock = vi.fn();
const deleteJobMock = vi.fn();
const startWaitingJobMock = vi.fn();
const pauseWaitingJobMock = vi.fn();
const resolveJobMock = vi.fn();
const patchJobMock = vi.fn();
const cancelIsoRipMock = vi.fn();
const retryTitlesReadMock = vi.fn();
const ripWholeDiscMock = vi.fn();
vi.mock('$lib/api/jobs', () => ({
	abandonJob: (...a: unknown[]) => abandonJobMock(...a),
	deleteJob: (...a: unknown[]) => deleteJobMock(...a),
	startWaitingJob: (...a: unknown[]) => startWaitingJobMock(...a),
	pauseWaitingJob: (...a: unknown[]) => pauseWaitingJobMock(...a),
	resolveJob: (...a: unknown[]) => resolveJobMock(...a),
	patchJob: (...a: unknown[]) => patchJobMock(...a),
	retryTitlesRead: (...a: unknown[]) => retryTitlesReadMock(...a),
	ripWholeDisc: (...a: unknown[]) => ripWholeDiscMock(...a)
}));
vi.mock('$lib/api/iso', () => ({
	cancelIsoRip: (...a: unknown[]) => cancelIsoRipMock(...a)
}));

import { DiscReviewJobActions } from '$lib/stores/disc-review-job-actions.svelte';
import { createJob } from '../../__fixtures__/job';
import { ApiError } from '$lib/api/client';

const calls: string[] = [];
const dismiss = vi.fn(() => calls.push('dismiss'));
const refresh = vi.fn((): void | Promise<void> => void calls.push('refresh'));

function make() {
	return new DiscReviewJobActions({ dismiss, refresh });
}

function deferred() {
	let resolve!: () => void;
	const promise = new Promise<void>((r) => (resolve = r));
	return { promise, resolve };
}

beforeEach(() => {
	for (const m of [
		abandonJobMock,
		deleteJobMock,
		startWaitingJobMock,
		pauseWaitingJobMock,
		resolveJobMock,
		patchJobMock,
		cancelIsoRipMock,
		retryTitlesReadMock,
		ripWholeDiscMock,
		dismiss,
		refresh
	]) {
		m.mockReset();
	}
	calls.length = 0;
	dismiss.mockImplementation(() => calls.push('dismiss'));
	refresh.mockImplementation(() => void calls.push('refresh'));
});

function expectIdle(a: DiscReviewJobActions) {
	expect(a.cancelling).toBe(false);
	expect(a.deleting).toBe(false);
	expect(a.starting).toBe(false);
	expect(a.pauseBusy).toBe(false);
	expect(a.retryingTitles).toBe(false);
	expect(a.titlesRetryPending).toBe(false);
	expect(a.confirmDelete).toBe(false);
	expect(a.confirmCancel).toBe(false);
	expect(a.errorMessage).toBeNull();
	expect(dismiss).not.toHaveBeenCalled();
	expect(refresh).not.toHaveBeenCalled();
}

describe('DiscReviewJobActions', () => {
	it('starts idle with no error', () => {
		expectIdle(make());
	});

	it('dismissError clears the message', () => {
		const a = make();
		a.errorMessage = 'boom';
		a.dismissError();
		expect(a.errorMessage).toBeNull();
	});

	describe('cancel', () => {
		it('does nothing without a job', async () => {
			const a = make();
			await a.cancel(undefined, false, null);
			expect(abandonJobMock).not.toHaveBeenCalled();
			expect(cancelIsoRipMock).not.toHaveBeenCalled();
			expectIdle(a);
		});

		it('closes an open confirmation when the job vanished', async () => {
			const a = make();
			a.confirmCancel = true;
			await a.cancel(undefined, false, null);
			expect(a.confirmCancel).toBe(false);
			expect(abandonJobMock).not.toHaveBeenCalled();
		});

		it('abandons the job, then dismisses and refreshes, with the flag up while pending', async () => {
			const d = deferred();
			abandonJobMock.mockReturnValue(d.promise);
			const a = make();
			a.errorMessage = 'old';
			a.confirmCancel = true;
			const p = a.cancel(createJob({ id: 'j1' }), false, null);
			expect(a.confirmCancel).toBe(false);
			expect(a.cancelling).toBe(true);
			expect(a.errorMessage).toBeNull();
			d.resolve();
			await p;
			expect(abandonJobMock).toHaveBeenCalledWith('j1', null);
			expect(calls).toEqual(['dismiss', 'refresh']);
			expect(a.cancelling).toBe(false);
		});

		it('cancels the ISO rip by drive for an ISO name with a drive_id', async () => {
			cancelIsoRipMock.mockResolvedValue(undefined);
			await make().cancel(createJob({ id: 'j1', drive_id: 'drv_9' }), true, null);
			expect(cancelIsoRipMock).toHaveBeenCalledWith('drv_9', null);
			expect(abandonJobMock).not.toHaveBeenCalled();
		});

		it('abandons the job for an ISO name without a drive_id', async () => {
			abandonJobMock.mockResolvedValue(undefined);
			await make().cancel(createJob({ id: 'j1', drive_id: null }), true, null);
			expect(abandonJobMock).toHaveBeenCalledWith('j1', null);
			expect(cancelIsoRipMock).not.toHaveBeenCalled();
		});

		it('shows an Error failure message', async () => {
			abandonJobMock.mockRejectedValue(new Error('nope'));
			const a = make();
			await a.cancel(createJob(), false, null);
			expect(a.errorMessage).toBe('nope');
			expect(a.cancelling).toBe(false);
			expect(calls).toEqual([]);
		});

		it('shows the fallback for a non-Error failure', async () => {
			abandonJobMock.mockRejectedValue('x');
			const a = make();
			await a.cancel(createJob(), false, null);
			expect(a.errorMessage).toBe('Failed to cancel the job');
			expect(a.cancelling).toBe(false);
			expect(calls).toEqual([]);
		});
	});

	describe('remove', () => {
		it('does nothing without a job', async () => {
			const a = make();
			await a.remove(undefined, null);
			expect(deleteJobMock).not.toHaveBeenCalled();
			expectIdle(a);
		});

		it('closes an open confirmation when the job vanished', async () => {
			const a = make();
			a.confirmDelete = true;
			await a.remove(undefined, null);
			expect(a.confirmDelete).toBe(false);
			expect(deleteJobMock).not.toHaveBeenCalled();
		});

		it('closes the confirmation, deletes, then dismisses and refreshes', async () => {
			const d = deferred();
			deleteJobMock.mockReturnValue(d.promise);
			const a = make();
			a.confirmDelete = true;
			a.errorMessage = 'old';
			const p = a.remove(createJob({ id: 'j1' }), null);
			expect(a.confirmDelete).toBe(false);
			expect(a.deleting).toBe(true);
			expect(a.errorMessage).toBeNull();
			d.resolve();
			await p;
			expect(deleteJobMock).toHaveBeenCalledWith('j1', null);
			expect(calls).toEqual(['dismiss', 'refresh']);
			expect(a.deleting).toBe(false);
		});

		it('shows an Error failure message', async () => {
			deleteJobMock.mockRejectedValue(new Error('nope'));
			const a = make();
			await a.remove(createJob(), null);
			expect(a.errorMessage).toBe('nope');
			expect(a.deleting).toBe(false);
			expect(calls).toEqual([]);
		});

		it('shows the fallback for a non-Error failure', async () => {
			deleteJobMock.mockRejectedValue('x');
			const a = make();
			await a.remove(createJob(), null);
			expect(a.errorMessage).toBe('Failed to delete the job');
			expect(a.deleting).toBe(false);
			expect(calls).toEqual([]);
		});
	});

	describe('startRip', () => {
		it('does nothing without a job', async () => {
			const a = make();
			await a.startRip(undefined, createJob(), () => true);
			expect(resolveJobMock).not.toHaveBeenCalled();
			expectIdle(a);
		});

		it('resolves the job, then dismisses and refreshes, with the flag up while pending', async () => {
			const d = deferred();
			resolveJobMock.mockReturnValue(d.promise);
			const a = make();
			a.errorMessage = 'old';
			const p = a.startRip(
				createJob({ id: 'j1', title: 'Movie', year: 2020, disc_number: 1, disc_total: 2 }),
				undefined,
				() => false
			);
			expect(a.starting).toBe(true);
			expect(a.errorMessage).toBeNull();
			d.resolve();
			await p;
			expect(resolveJobMock).toHaveBeenCalledWith('j1', {
				title: 'Movie',
				year: 2020,
				disc_number: 1,
				disc_total: 2
			});
			expect(calls).toEqual(['dismiss', 'refresh']);
			expect(a.starting).toBe(false);
		});

		it('stays busy until a refresh that returns a promise has settled', async () => {
			const reload = deferred();
			refresh.mockImplementation(() => reload.promise);
			resolveJobMock.mockResolvedValue(undefined);
			const a = make();
			const p = a.startRip(createJob({ id: 'j1', title: 'Movie' }), undefined, () => false);
			await vi.waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
			// The start landed; what shows the job has not caught up yet.
			expect(a.starting).toBe(true);
			reload.resolve();
			await p;
			expect(a.starting).toBe(false);
			expect(a.errorMessage).toBeNull();
		});

		it("uses detailJob's identity over job's", async () => {
			resolveJobMock.mockResolvedValue(undefined);
			await make().startRip(
				createJob({ id: 'j1', title: 'Old', year: 1999 }),
				createJob({ id: 'j1', title: 'Fresh', year: 2021, disc_number: 3, disc_total: 4 }),
				() => false
			);
			expect(resolveJobMock).toHaveBeenCalledWith('j1', {
				title: 'Fresh',
				year: 2021,
				disc_number: 3,
				disc_total: 4
			});
		});

		it.each([['   '], [''], [null]])('refuses a blank title (%j) without a request', async (title) => {
			const a = make();
			await a.startRip(createJob({ title }), undefined, () => false);
			expect(a.errorMessage).toBe('Set a title before starting.');
			expect(a.starting).toBe(false);
			expect(resolveJobMock).not.toHaveBeenCalled();
			expect(calls).toEqual([]);
		});

		it('trims the title and sends null year, disc_number and disc_total', async () => {
			resolveJobMock.mockResolvedValue(undefined);
			await make().startRip(
				createJob({ id: 'j1', title: '  Movie  ', year: null, disc_number: null, disc_total: null }),
				undefined,
				() => false
			);
			expect(resolveJobMock).toHaveBeenCalledWith('j1', {
				title: 'Movie',
				year: null,
				disc_number: null,
				disc_total: null
			});
		});

		it.each([['  '], [null]])(
			'at the review gate, starts directly with a blank title (%j), no resolve',
			async (title) => {
				startWaitingJobMock.mockResolvedValue(undefined);
				const a = make();
				await a.startRip(createJob({ id: 'j1', title }), undefined, () => true);
				expect(resolveJobMock).not.toHaveBeenCalled();
				expect(startWaitingJobMock).toHaveBeenCalledWith('j1');
				expect(a.errorMessage).toBeNull();
				expect(calls).toEqual(['dismiss', 'refresh']);
			}
		);

		it('at the review gate, starts directly on an unidentified disc, no resolve', async () => {
			startWaitingJobMock.mockResolvedValue(undefined);
			await make().startRip(
				createJob({ id: 'j1', title: 'SCI_FI_LABEL', metadata_json: { flags: { unidentified: true } } }),
				undefined,
				() => true
			);
			expect(resolveJobMock).not.toHaveBeenCalled();
			expect(startWaitingJobMock).toHaveBeenCalledWith('j1');
		});

		it('at the review gate, a failed direct start shows the error and does not dismiss', async () => {
			startWaitingJobMock.mockRejectedValue(new Error('nope'));
			const a = make();
			await a.startRip(createJob({ id: 'j1', title: '' }), undefined, () => true);
			expect(a.errorMessage).toBe('nope');
			expect(calls).toEqual([]);
		});

		it('at the review gate, an identified disc with a title resolves, then starts', async () => {
			const order: string[] = [];
			resolveJobMock.mockImplementation(async () => order.push('resolve'));
			startWaitingJobMock.mockImplementation(async () => order.push('start'));
			await make().startRip(createJob({ id: 'j1', title: 'Typed' }), undefined, () => true);
			expect(order).toEqual(['resolve', 'start']);
		});

		it('starts the waiting job too when the review gate is on', async () => {
			resolveJobMock.mockResolvedValue(undefined);
			startWaitingJobMock.mockResolvedValue(undefined);
			await make().startRip(createJob({ id: 'j1' }), undefined, () => true);
			expect(startWaitingJobMock).toHaveBeenCalledWith('j1');
		});

		it('reads the review gate after the resolve lands, so a countdown start in between skips startWaitingJob', async () => {
			let gate = true;
			resolveJobMock.mockImplementation(async () => {
				gate = false;
			});
			await make().startRip(createJob({ id: 'j1' }), undefined, () => gate);
			expect(startWaitingJobMock).not.toHaveBeenCalled();
			expect(calls).toEqual(['dismiss', 'refresh']);
		});

		it('does not start the waiting job when the review gate is off', async () => {
			resolveJobMock.mockResolvedValue(undefined);
			await make().startRip(createJob({ id: 'j1' }), undefined, () => false);
			expect(startWaitingJobMock).not.toHaveBeenCalled();
		});

		it('shows an Error failure message', async () => {
			resolveJobMock.mockRejectedValue(new Error('nope'));
			const a = make();
			await a.startRip(createJob(), undefined, () => false);
			expect(a.errorMessage).toBe('nope');
			expect(a.starting).toBe(false);
			expect(calls).toEqual([]);
		});

		it('shows the fallback for a non-Error failure', async () => {
			resolveJobMock.mockRejectedValue('x');
			const a = make();
			await a.startRip(createJob(), undefined, () => false);
			expect(a.errorMessage).toBe('Failed to start the rip');
			expect(a.starting).toBe(false);
			expect(calls).toEqual([]);
		});
	});

	describe('setPaused', () => {
		it('does nothing without a job', async () => {
			const a = make();
			await a.setPaused(undefined, true);
			expect(pauseWaitingJobMock).not.toHaveBeenCalled();
			expectIdle(a);
		});

		it.each([true, false])('sends pause=%s, then refreshes only', async (paused) => {
			const d = deferred();
			pauseWaitingJobMock.mockReturnValue(d.promise);
			const a = make();
			a.errorMessage = 'old';
			const p = a.setPaused(createJob({ id: 'j1' }), paused);
			expect(a.pauseBusy).toBe(true);
			expect(a.errorMessage).toBeNull();
			d.resolve();
			await p;
			expect(pauseWaitingJobMock).toHaveBeenCalledWith('j1', paused);
			expect(calls).toEqual(['refresh']);
			expect(a.pauseBusy).toBe(false);
		});

		it('shows an Error failure message', async () => {
			pauseWaitingJobMock.mockRejectedValue(new Error('nope'));
			const a = make();
			await a.setPaused(createJob(), true);
			expect(a.errorMessage).toBe('nope');
			expect(a.pauseBusy).toBe(false);
			expect(calls).toEqual([]);
		});

		it('shows the fallback for a non-Error failure', async () => {
			pauseWaitingJobMock.mockRejectedValue('x');
			const a = make();
			await a.setPaused(createJob(), true);
			expect(a.errorMessage).toBe('Failed to update pause');
			expect(a.pauseBusy).toBe(false);
			expect(calls).toEqual([]);
		});
	});
});

describe('DiscReviewJobActions setVersions', () => {
	it('does nothing without a job', async () => {
		const a = make();
		await a.setVersions(undefined, true);
		expect(patchJobMock).not.toHaveBeenCalled();
	});

	it('patches the job field and refreshes', async () => {
		patchJobMock.mockResolvedValue(undefined);
		const a = make();
		await a.setVersions(createJob({ id: 'j1' }), false);
		expect(patchJobMock).toHaveBeenCalledWith('j1', { tick_one_version: false });
		expect(calls).toEqual(['refresh']);
		expect(a.errorMessage).toBeNull();
	});

	it('shows a failed change in the error banner', async () => {
		patchJobMock.mockRejectedValue(new Error('nope'));
		const a = make();
		await a.setVersions(createJob({ id: 'j1' }), true);
		expect(a.errorMessage).toContain('nope');
		expect(refresh).not.toHaveBeenCalled();
	});
});

describe('DiscReviewJobActions setRipMethod', () => {
	it('does nothing without a job', async () => {
		await make().setRipMethod(undefined, 'auto');
		expect(patchJobMock).not.toHaveBeenCalled();
	});

	it.each(['per_title', null] as const)('patches %s and refreshes', async (method) => {
		patchJobMock.mockResolvedValue(undefined);
		const a = make();
		await a.setRipMethod(createJob({ id: 'j1' }), method);
		expect(patchJobMock).toHaveBeenCalledWith('j1', { rip_method: method });
		expect(calls).toEqual(['refresh']);
		expect(a.errorMessage).toBeNull();
	});

	it('ends only once the refresh has, so the caller can wait for the new plan', async () => {
		patchJobMock.mockResolvedValue(undefined);
		const reload = deferred();
		refresh.mockReturnValueOnce(reload.promise);
		let ended = false;
		const change = make()
			.setRipMethod(createJob({ id: 'j1' }), 'mkv_all')
			.then(() => (ended = true));
		await vi.waitFor(() => expect(refresh).toHaveBeenCalled());
		expect(ended).toBe(false);
		reload.resolve();
		await change;
		expect(ended).toBe(true);
	});

	it('shows a failed change in the error banner', async () => {
		patchJobMock.mockRejectedValue(new Error('nope'));
		const a = make();
		await a.setRipMethod(createJob({ id: 'j1' }), 'auto');
		expect(a.errorMessage).toContain('nope');
		expect(refresh).not.toHaveBeenCalled();
	});
});

describe('DiscReviewJobActions.retryTitles', () => {
	const reload = vi.fn();

	beforeEach(() => {
		reload.mockReset();
		reload.mockResolvedValue('pending');
	});

	it('does nothing without a job', async () => {
		const a = make();
		await a.retryTitles(undefined, reload);
		expect(retryTitlesReadMock).not.toHaveBeenCalled();
		expect(reload).not.toHaveBeenCalled();
		expectIdle(a);
	});

	it('asks for the read, marks it pending and reloads once, busy while it runs', async () => {
		const d = deferred();
		retryTitlesReadMock.mockReturnValue(d.promise);
		const a = make();
		a.errorMessage = 'old';
		const p = a.retryTitles(createJob({ id: 'j1' }), reload);
		expect(a.retryingTitles).toBe(true);
		expect(a.errorMessage).toBeNull();
		d.resolve();
		await p;
		expect(retryTitlesReadMock).toHaveBeenCalledWith('j1');
		expect(a.titlesRetryPending).toBe(true);
		expect(reload).toHaveBeenCalledTimes(1);
		expect(calls).toEqual([]);
		expect(dismiss).not.toHaveBeenCalled();
		expect(a.retryingTitles).toBe(false);
	});

	it('takes a 409 for a read already running as pending, without an error', async () => {
		retryTitlesReadMock.mockRejectedValue(new ApiError(409, 'only offered once MakeMKV has failed', {}));
		const a = make();
		await a.retryTitles(createJob(), reload);
		expect(reload).toHaveBeenCalledTimes(1);
		expect(a.titlesRetryPending).toBe(true);
		expect(a.errorMessage).toBeNull();
		expect(a.retryingTitles).toBe(false);
	});

	it("shows the backend's sentence for a 409 while the read still reads failed", async () => {
		retryTitlesReadMock.mockRejectedValue(new ApiError(409, "the drive's ripper is offline", {}));
		reload.mockResolvedValue('failed');
		const a = make();
		await a.retryTitles(createJob(), reload);
		expect(a.titlesRetryPending).toBe(false);
		expect(a.errorMessage).toBe("the drive's ripper is offline");
	});

	it("shows the backend's sentence for another refusal without reloading", async () => {
		retryTitlesReadMock.mockRejectedValue(new ApiError(400, 'no disc loaded in the drive', {}));
		const a = make();
		await a.retryTitles(createJob(), reload);
		expect(reload).not.toHaveBeenCalled();
		expect(a.errorMessage).toBe('no disc loaded in the drive');
		expect(calls).toEqual([]);
	});

	it('shows the fallback for a non-Error failure', async () => {
		retryTitlesReadMock.mockRejectedValue('x');
		const a = make();
		await a.retryTitles(createJob(), reload);
		expect(a.errorMessage).toBe('Failed to retry the title read');
	});
});

describe('DiscReviewJobActions.ripWholeDisc', () => {
	it('does nothing without a job', async () => {
		const a = make();
		await a.ripWholeDisc(undefined, 'data');
		expect(ripWholeDiscMock).not.toHaveBeenCalled();
		expectIdle(a);
	});

	it.each(['data', 'iso'] as const)('starts the %s copy, then dismisses and refreshes', async (copyAs) => {
		const d = deferred();
		ripWholeDiscMock.mockReturnValue(d.promise);
		const a = make();
		const p = a.ripWholeDisc(createJob({ id: 'j1' }), copyAs);
		expect(a.starting).toBe(true);
		d.resolve();
		await p;
		expect(ripWholeDiscMock).toHaveBeenCalledWith('j1', copyAs);
		expect(calls).toEqual(['dismiss', 'refresh']);
		expect(a.starting).toBe(false);
	});

	it("shows the backend's sentence when it is refused", async () => {
		ripWholeDiscMock.mockRejectedValue(new Error('built-in session iso is not seeded'));
		const a = make();
		await a.ripWholeDisc(createJob(), 'iso');
		expect(a.errorMessage).toBe('built-in session iso is not seeded');
		expect(calls).toEqual([]);
	});
});
