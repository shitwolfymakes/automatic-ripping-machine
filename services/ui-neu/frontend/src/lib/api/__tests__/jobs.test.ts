import { describe, it, expect, vi, beforeEach } from 'vitest';

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn(() => Promise.resolve({ candidates: [] })) }));
vi.mock('../client', async (orig) => {
	const actual = (await orig()) as Record<string, unknown>;
	return { ...actual, apiFetch };
});

import { clearFilenameOverrides, fetchMatchDetails, searchMetadata } from '../jobs';

describe('match picker API helpers', () => {
	beforeEach(() => apiFetch.mockClear());

	it('searchMetadata sends no page for the first page', async () => {
		await searchMetadata('kolchak', 'tv', 'tmdb');
		expect((apiFetch.mock.calls[0] as unknown[])[0]).toBe('/api/metadata/search?title=kolchak&type=tv&provider=tmdb');
	});

	it('searchMetadata sends the page after the first', async () => {
		await searchMetadata('kolchak', 'tv', 'tmdb', 3);
		expect((apiFetch.mock.calls[0] as unknown[])[0]).toBe(
			'/api/metadata/search?title=kolchak&type=tv&provider=tmdb&page=3'
		);
	});

	it('fetchMatchDetails builds the details URL', async () => {
		await fetchMatchDetails('tvmaze', 'tv', '1');
		expect((apiFetch.mock.calls[0] as unknown[])[0]).toBe('/api/metadata/details?provider=tvmaze&type=tv&id=1');
	});
});

describe('clearFilenameOverrides', () => {
	beforeEach(() => apiFetch.mockClear());

	it('reverts custom_filename on each track in one PATCH, so the manual claim goes with the value', async () => {
		await clearFilenameOverrides('job_1', ['trk_a', 'trk_b']);
		const [url, init] = apiFetch.mock.calls[0] as unknown as [string, RequestInit];
		expect(url).toBe('/api/jobs/job_1');
		expect(init.method).toBe('PATCH');
		expect(JSON.parse(init.body as string)).toEqual({
			tracks: [
				{ track_id: 'trk_a', revert_fields: ['custom_filename'] },
				{ track_id: 'trk_b', revert_fields: ['custom_filename'] }
			]
		});
	});
});
