import { describe, it, expect, vi, beforeEach, type Mock } from 'vitest';

vi.mock('$lib/api/transcoder', () => ({
	retryTranscoderJob: vi.fn(),
	deleteTranscoderJob: vi.fn(),
	stopTranscoderJob: vi.fn()
}));

import { retryTranscoderJob, deleteTranscoderJob, stopTranscoderJob } from '$lib/api/transcoder';
import { TranscodeTaskActions } from '../transcode-task-actions.svelte';

describe('TranscodeTaskActions', () => {
	let reload: Mock<() => void>;
	let actions: TranscodeTaskActions;

	beforeEach(() => {
		vi.mocked(retryTranscoderJob)
			.mockReset()
			.mockResolvedValue(undefined as never);
		vi.mocked(deleteTranscoderJob)
			.mockReset()
			.mockResolvedValue(undefined as never);
		reload = vi.fn();
		actions = new TranscodeTaskActions(reload);
	});

	it('starts with no error', () => {
		expect(actions.error).toBeNull();
	});

	it('retry succeeds with no error and reloads once', async () => {
		await actions.retry('t1');
		expect(retryTranscoderJob).toHaveBeenCalledWith('t1');
		expect(actions.error).toBeNull();
		expect(reload).toHaveBeenCalledTimes(1);
	});

	it('retry failing with an Error shows its message and still reloads', async () => {
		vi.mocked(retryTranscoderJob).mockRejectedValue(new Error('409 conflict'));
		await actions.retry('t1');
		expect(actions.error).toBe('409 conflict');
		expect(reload).toHaveBeenCalledTimes(1);
	});

	it('retry failing with a non-Error shows "Retry failed" and still reloads', async () => {
		vi.mocked(retryTranscoderJob).mockRejectedValue('nope');
		await actions.retry('t1');
		expect(actions.error).toBe('Retry failed');
		expect(reload).toHaveBeenCalledTimes(1);
	});

	it('clears an earlier error when an action starts', async () => {
		vi.mocked(retryTranscoderJob).mockRejectedValueOnce(new Error('boom'));
		await actions.retry('t1');
		expect(actions.error).toBe('boom');
		await actions.retry('t1');
		expect(actions.error).toBeNull();
	});

	it('remove succeeding deletes and reloads once', async () => {
		await actions.remove('t1');
		expect(deleteTranscoderJob).toHaveBeenCalledWith('t1');
		expect(actions.error).toBeNull();
		expect(reload).toHaveBeenCalledTimes(1);
	});

	it('remove failing with a non-Error shows "Delete failed"', async () => {
		vi.mocked(deleteTranscoderJob).mockRejectedValue('nope');
		await actions.remove('t1');
		expect(actions.error).toBe('Delete failed');
		expect(reload).toHaveBeenCalledTimes(1);
	});

	it('stop succeeding stops and reloads once', async () => {
		vi.mocked(stopTranscoderJob)
			.mockReset()
			.mockResolvedValue(undefined as never);
		await actions.stop('t1');
		expect(stopTranscoderJob).toHaveBeenCalledWith('t1');
		expect(actions.error).toBeNull();
		expect(reload).toHaveBeenCalledTimes(1);
	});

	it('stop failing with a non-Error shows "Stop failed"', async () => {
		vi.mocked(stopTranscoderJob).mockReset().mockRejectedValue('nope');
		await actions.stop('t1');
		expect(actions.error).toBe('Stop failed');
		expect(reload).toHaveBeenCalledTimes(1);
	});

	it.each([
		[{ status: 'in_progress', pool: null }, stopTranscoderJob, deleteTranscoderJob],
		[{ status: 'queued', pool: 'gpu' }, stopTranscoderJob, deleteTranscoderJob],
		[{ status: 'queued', pool: null }, deleteTranscoderJob, stopTranscoderJob]
	] as const)('cancel of %j stops a running task and removes a held one', async (state, sent, notSent) => {
		vi.mocked(stopTranscoderJob)
			.mockReset()
			.mockResolvedValue(undefined as never);
		await actions.cancel({ id: 't1', ...state });
		expect(sent).toHaveBeenCalledWith('t1');
		expect(notSent).not.toHaveBeenCalled();
		expect(reload).toHaveBeenCalledTimes(1);
	});

	it('dismiss clears the error', async () => {
		vi.mocked(retryTranscoderJob).mockRejectedValue(new Error('boom'));
		await actions.retry('t1');
		actions.dismiss();
		expect(actions.error).toBeNull();
	});
});
