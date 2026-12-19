import { describe, it, expect } from 'vitest';
import { isUnmatched } from '../match';
import { createJob } from '$lib/__fixtures__/job';
import { readJobMetadata } from '$lib/jobs/metadata';
import type { JobView } from '$lib/types/api.gen';

const meta = (job: JobView) => readJobMetadata(job.metadata_json, job);
const withImdb = (job: Partial<JobView>) =>
	createJob({ ...job, metadata_json: { identity: { provider: 'omdb', external_ids: { imdb: 'tt1' } } } });

describe('isUnmatched', () => {
	it('is true for a movie with no title and no IMDb id', () => {
		const job = createJob({ title: null });
		expect(isUnmatched(job, meta(job), false)).toBe(true);
	});

	it('is false for a movie with a title', () => {
		const job = createJob({ title: 'Alien' });
		expect(isUnmatched(job, meta(job), false)).toBe(false);
	});

	it('is false for a job with an IMDb id, whatever its title', () => {
		const job = withImdb({ title: null });
		expect(isUnmatched(job, meta(job), false)).toBe(false);
	});

	it('is true for a TV disc with no series, even with a title', () => {
		const job = createJob({ title: 'Show', has_series: false });
		expect(isUnmatched(job, meta(job), true)).toBe(true);
	});

	it('is false for a TV disc with a series', () => {
		const job = createJob({ title: null, has_series: true });
		expect(isUnmatched(job, meta(job), true)).toBe(false);
	});
});
