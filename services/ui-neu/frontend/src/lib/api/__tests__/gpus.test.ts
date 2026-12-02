import { describe, it, expect, vi, beforeEach } from 'vitest';

const mockFetch = vi.fn();
vi.stubGlobal('fetch', mockFetch);

function jsonResponse(data: unknown) {
	return { ok: true, status: 200, statusText: 'OK', json: () => Promise.resolve(data) };
}

import { fetchGpus, updateGpu, deleteGpu, probeGpu, probeAllGpus } from '../gpus';

beforeEach(() => mockFetch.mockReset());

describe('updateGpu', () => {
	it('PATCHes the limit alone', async () => {
		mockFetch.mockResolvedValue(jsonResponse({ id: 'gpu_1', max_concurrent_tasks: 3 }));
		const result = await updateGpu('gpu_1', { max_concurrent_tasks: 3 });
		expect(mockFetch).toHaveBeenCalledWith(
			'/api/gpus/gpu_1',
			expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ max_concurrent_tasks: 3 }) })
		);
		expect(result).toEqual({ id: 'gpu_1', max_concurrent_tasks: 3 });
	});

	it('PATCHes the enable switch alone', async () => {
		mockFetch.mockResolvedValue(jsonResponse({ id: 'gpu_1', enabled: false }));
		await updateGpu('gpu_1', { enabled: false });
		expect(mockFetch).toHaveBeenCalledWith(
			'/api/gpus/gpu_1',
			expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ enabled: false }) })
		);
	});
});

describe('the other GPU calls', () => {
	it('fetchGpus GETs the inventory', async () => {
		mockFetch.mockResolvedValue(jsonResponse([{ id: 'gpu_1' }]));
		expect(await fetchGpus()).toEqual([{ id: 'gpu_1' }]);
		expect(mockFetch).toHaveBeenCalledWith('/api/gpus', expect.anything());
	});

	it('deleteGpu, probeGpu and probeAllGpus hit their routes', async () => {
		mockFetch.mockResolvedValue({
			ok: true,
			status: 204,
			statusText: 'No Content',
			json: () => Promise.reject(new Error('no body'))
		});
		await deleteGpu('gpu_1');
		await probeGpu('gpu_1');
		await probeAllGpus();
		const calls = mockFetch.mock.calls.map((c) => [c[0], c[1].method]);
		expect(calls).toEqual([
			['/api/gpus/gpu_1', 'DELETE'],
			['/api/gpus/gpu_1/probe', 'POST'],
			['/api/gpus/probe', 'POST']
		]);
	});
});
