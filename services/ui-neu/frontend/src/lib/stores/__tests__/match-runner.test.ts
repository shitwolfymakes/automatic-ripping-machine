import { describe, it, expect, vi, beforeEach } from 'vitest';
import type { MatchPreview, MatchRequest } from '$lib/types/api.gen';
import { ApiError } from '$lib/api/client';
import { MatchRunner } from '../match-runner.svelte';

const matchIdentity = vi.fn();
vi.mock('$lib/api/identity', () => ({
	matchIdentity: (...a: unknown[]) => matchIdentity(...a)
}));

const PREVIEW = { tracks: [], outcomes: [{ source: 'tmdb', status: 'ok' }] } as unknown as MatchPreview;
const FAILED = (detail?: string) =>
	({ tracks: [], outcomes: [{ source: 'tmdb', status: 'error', detail }] }) as unknown as MatchPreview;
const PREVIEW_REQ = { source: 'tmdb', apply: false } as unknown as MatchRequest;
const APPLY_REQ = { source: 'tmdb', apply: true } as unknown as MatchRequest;

function setup(opts: { label?: string | null } = {}) {
	const state = { jobId: 'job-1', label: opts.label === undefined ? 'TMDb' : opts.label };
	const calls: string[] = [];
	const host = {
		jobId: vi.fn(() => state.jobId),
		placementLabel: vi.fn(() => state.label),
		closeForm: vi.fn(() => void calls.push('close')),
		reload: vi.fn(async () => void calls.push('reload'))
	};
	return { state, calls, host, runner: new MatchRunner(host) };
}

function deferred<T>() {
	let resolve!: (v: T) => void;
	let reject!: (e: unknown) => void;
	const promise = new Promise<T>((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

beforeEach(() => {
	matchIdentity.mockReset();
});

describe('MatchRunner.run: a preview', () => {
	it('is busy while pending, then keeps the preview, its source and the request', async () => {
		const d = deferred<MatchPreview>();
		matchIdentity.mockReturnValue(d.promise);
		const { runner, host } = setup();
		const p = runner.run(PREVIEW_REQ);
		expect(runner.busy).toBe(true);
		d.resolve(PREVIEW);
		await p;
		expect(matchIdentity).toHaveBeenCalledWith('job-1', PREVIEW_REQ);
		expect(runner.busy).toBe(false);
		expect(runner.preview).toEqual(PREVIEW);
		expect(runner.previewSource).toBe('tmdb');
		expect(runner.error).toBeNull();
		expect(host.closeForm).not.toHaveBeenCalled();
		expect(host.reload).not.toHaveBeenCalled();
	});

	it('keeps a null source when the request names none', async () => {
		matchIdentity.mockResolvedValue(PREVIEW);
		const { runner } = setup();
		await runner.run({ apply: false } as unknown as MatchRequest);
		expect(runner.previewSource).toBeNull();
	});

	it('names the label and the detail when an outcome failed, without reloading', async () => {
		matchIdentity.mockResolvedValue(FAILED('rate limited'));
		const { runner, host } = setup();
		await runner.run(PREVIEW_REQ);
		expect(runner.error).toBe(
			"TMDb didn't answer (rate limited). Nothing changed; the placement below is still TMDb's."
		);
		expect(runner.preview).toBeNull();
		expect(runner.busy).toBe(false);
		expect(host.reload).not.toHaveBeenCalled();
	});

	it('says "error" when a failed outcome has no detail', async () => {
		matchIdentity.mockResolvedValue(FAILED());
		const { runner } = setup();
		await runner.run(PREVIEW_REQ);
		expect(runner.error).toContain('(error)');
	});
});

describe('MatchRunner.applyPreview', () => {
	it('applies the request behind the preview with apply: true', async () => {
		matchIdentity.mockResolvedValueOnce(PREVIEW).mockResolvedValueOnce(PREVIEW);
		const { runner } = setup();
		await runner.run(PREVIEW_REQ);
		await runner.applyPreview();
		expect(matchIdentity).toHaveBeenLastCalledWith('job-1', { ...PREVIEW_REQ, apply: true });
	});

	it('sends nothing without a preview', () => {
		const { runner } = setup();
		expect(runner.applyPreview()).toBeUndefined();
		expect(matchIdentity).not.toHaveBeenCalled();
	});
});

describe('MatchRunner.run: an apply', () => {
	it('drops the preview, closes the form, then reloads', async () => {
		matchIdentity.mockResolvedValueOnce(PREVIEW).mockResolvedValueOnce(PREVIEW);
		const { runner, calls, host } = setup();
		await runner.run(PREVIEW_REQ);
		expect(runner.preview).toEqual(PREVIEW);
		let previewAtClose: unknown = 'unset';
		host.closeForm.mockImplementation(() => {
			previewAtClose = runner.preview;
			calls.push('close');
		});
		await runner.run(APPLY_REQ);
		expect(previewAtClose).toBeNull();
		expect(runner.preview).toBeNull();
		expect(runner.previewSource).toBeNull();
		expect(calls).toEqual(['close', 'reload']);
		expect(runner.busy).toBe(false);
	});

	it('reloads first when an outcome failed, then reports it', async () => {
		matchIdentity.mockResolvedValue(FAILED('boom'));
		const { runner, calls, host } = setup();
		await runner.run(APPLY_REQ);
		expect(calls).toEqual(['reload']);
		expect(host.closeForm).not.toHaveBeenCalled();
		expect(runner.error).toContain('(boom)');
		expect(runner.busy).toBe(false);
	});

	it('leaves no error when the job changed during the failed-outcome reload', async () => {
		matchIdentity.mockResolvedValue(FAILED('boom'));
		const { runner, state, host } = setup();
		host.reload.mockImplementation(async () => {
			state.jobId = 'job-2';
		});
		await runner.run(APPLY_REQ);
		expect(runner.error).toBeNull();
		expect(runner.preview).toBeNull();
		expect(runner.busy).toBe(false);
	});
});

describe('MatchRunner.run: a rejection', () => {
	it("reports an Error's message and the placement label's sentence", async () => {
		matchIdentity.mockRejectedValue(new Error('offline'));
		const { runner } = setup();
		await runner.run(PREVIEW_REQ);
		expect(runner.error).toBe("TMDb didn't answer (offline). Nothing changed; the placement below is still TMDb's.");
		expect(runner.busy).toBe(false);
	});

	it('says "error" for anything else, and "unchanged" with no placement label', async () => {
		matchIdentity.mockRejectedValue('nope');
		const { runner } = setup({ label: null });
		await runner.run(PREVIEW_REQ);
		expect(runner.error).toBe("TMDb didn't answer (error). Nothing changed; the placement below is unchanged.");
	});

	it("blames ARM's server, not the provider, for a 500 with no detail", async () => {
		matchIdentity.mockRejectedValue(new ApiError(500, 'API 500: ', null));
		const { runner } = setup();
		await runner.run(APPLY_REQ);
		expect(runner.error).toBe(
			"Couldn't apply the match: ARM's server hit an error (HTTP 500). Nothing changed; the placement below is still TMDb's."
		);
	});

	it("gives the backend's detail for one of ARM's own refusals", async () => {
		matchIdentity.mockRejectedValue(
			new ApiError(409, 'job job-1 has no disc scan to match', { detail: 'job job-1 has no disc scan to match' })
		);
		const { runner } = setup();
		await runner.run(PREVIEW_REQ);
		expect(runner.error).toBe(
			"Couldn't preview the match: job job-1 has no disc scan to match. Nothing changed; the placement below is still TMDb's."
		);
	});

	it.each([502, 503])('still names the provider for the backend provider status %i', async (status) => {
		matchIdentity.mockRejectedValue(new ApiError(status, 'tmdb: timed out', { detail: 'tmdb: timed out' }));
		const { runner } = setup();
		await runner.run(PREVIEW_REQ);
		expect(runner.error).toBe(
			"TMDb didn't answer (tmdb: timed out). Nothing changed; the placement below is still TMDb's."
		);
	});

	it('says an apply that never reached the server may or may not have landed', async () => {
		matchIdentity.mockRejectedValue(new TypeError('Failed to fetch'));
		const { runner } = setup();
		await runner.run(APPLY_REQ);
		expect(runner.error).toBe("Couldn't reach ARM's server to apply the match. Reload to see whether it was applied.");
	});

	it('says a preview that never reached the server could not be sent', async () => {
		matchIdentity.mockRejectedValue(new TypeError('Failed to fetch'));
		const { runner } = setup();
		await runner.run(PREVIEW_REQ);
		expect(runner.error).toBe("Couldn't reach ARM's server to preview the match.");
	});

	it('reads a request that names no apply as a preview', async () => {
		matchIdentity.mockRejectedValue(new TypeError('Failed to fetch'));
		const { runner } = setup();
		await runner.run({ source: 'tmdb' } as unknown as MatchRequest);
		expect(runner.error).toBe("Couldn't reach ARM's server to preview the match.");
	});
});

describe('MatchRunner: stale runs', () => {
	it('drops a preview made stale by drop while pending', async () => {
		const d = deferred<MatchPreview>();
		matchIdentity.mockReturnValue(d.promise);
		const { runner } = setup();
		const p = runner.run(PREVIEW_REQ);
		runner.drop();
		d.resolve(PREVIEW);
		await p;
		expect(runner.preview).toBeNull();
		expect(runner.error).toBeNull();
		expect(runner.busy).toBe(false);
	});

	it('drops a failed preview made stale by drop while pending', async () => {
		const d = deferred<MatchPreview>();
		matchIdentity.mockReturnValue(d.promise);
		const { runner } = setup();
		const p = runner.run(PREVIEW_REQ);
		runner.drop();
		d.reject(new Error('late'));
		await p;
		expect(runner.error).toBeNull();
	});

	it('drops a run whose job changed before its response', async () => {
		const d = deferred<MatchPreview>();
		matchIdentity.mockReturnValue(d.promise);
		const { runner, state, host } = setup();
		const p = runner.run(APPLY_REQ);
		state.jobId = 'job-2';
		d.resolve(PREVIEW);
		await p;
		expect(runner.preview).toBeNull();
		expect(runner.error).toBeNull();
		expect(host.closeForm).not.toHaveBeenCalled();
		expect(host.reload).not.toHaveBeenCalled();
		expect(runner.busy).toBe(false);
	});

	it('keeps an apply that a drop overtook, since only previews go stale that way', async () => {
		const d = deferred<MatchPreview>();
		matchIdentity.mockReturnValue(d.promise);
		const { runner, host } = setup();
		const p = runner.run(APPLY_REQ);
		runner.drop();
		d.resolve(PREVIEW);
		await p;
		expect(host.reload).toHaveBeenCalledOnce();
	});
});

describe('MatchRunner.drop and reset', () => {
	it('drop clears the preview, its source, the error and its retry', async () => {
		matchIdentity.mockResolvedValue(PREVIEW);
		const { runner } = setup();
		await runner.run(PREVIEW_REQ);
		const retry = vi.fn();
		runner.fail('x', retry);
		runner.drop();
		expect(runner.preview).toBeNull();
		expect(runner.previewSource).toBeNull();
		expect(runner.error).toBeNull();
		expect(runner.applyPreview()).toBeUndefined();
		runner.retry();
		expect(retry).not.toHaveBeenCalled();
	});

	it('reset drops the preview', async () => {
		matchIdentity.mockResolvedValue(PREVIEW);
		const { runner } = setup();
		await runner.run(PREVIEW_REQ);
		runner.reset();
		expect(runner.preview).toBeNull();
	});
});

describe('MatchRunner.fail and retry', () => {
	it('fail shows the message and retry runs the action it was given', () => {
		const { runner } = setup();
		const retry = vi.fn();
		runner.fail('Could not clear', retry);
		expect(runner.error).toBe('Could not clear');
		runner.retry();
		expect(retry).toHaveBeenCalledOnce();
	});

	it('retry does nothing before any failure', () => {
		const { runner } = setup();
		expect(() => runner.retry()).not.toThrow();
		expect(matchIdentity).not.toHaveBeenCalled();
	});

	it('retry after a failed run sends the same request again', async () => {
		matchIdentity.mockRejectedValueOnce(new Error('HTTP 502')).mockResolvedValueOnce(PREVIEW);
		const { runner } = setup();
		await runner.run(PREVIEW_REQ);
		expect(runner.error).not.toBeNull();
		runner.retry();
		await vi.waitFor(() => expect(runner.preview).toEqual(PREVIEW));
		expect(matchIdentity).toHaveBeenCalledTimes(2);
		expect(matchIdentity.mock.calls[1]).toEqual(['job-1', PREVIEW_REQ]);
	});
});
