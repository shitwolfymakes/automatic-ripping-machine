import { describe, it, expect } from 'vitest';
import { ApiError } from '$lib/api/client';
import {
	collisionLabel,
	collisionOwnerSuffix,
	collisionsFromApplyError,
	hasCrossJobCollision,
	hasDuplicateInRequest
} from '$lib/sessions/apply-collisions';

const collision = { output_path: '/out/a.mkv', reason: 'on_disk' } as any;

describe('collisionsFromApplyError', () => {
	it('returns the collisions from a 409 body', () => {
		const e = new ApiError(409, 'Conflict', { detail: { collisions: [collision] } });
		expect(collisionsFromApplyError(e)).toEqual([collision]);
	});

	it('returns an empty collisions array from a 409 as it is', () => {
		const e = new ApiError(409, 'Conflict', { detail: { collisions: [] } });
		expect(collisionsFromApplyError(e)).toEqual([]);
	});

	it('returns null for a 409 whose detail has no collisions', () => {
		expect(collisionsFromApplyError(new ApiError(409, 'Conflict', { detail: {} }))).toBeNull();
	});

	it('returns null for a 409 with no detail', () => {
		expect(collisionsFromApplyError(new ApiError(409, 'Conflict', {}))).toBeNull();
	});

	it('returns null for a 409 with a null body', () => {
		expect(collisionsFromApplyError(new ApiError(409, 'Conflict', null))).toBeNull();
	});

	it('returns null for a 409 whose body is a string', () => {
		expect(collisionsFromApplyError(new ApiError(409, 'Conflict', 'nope'))).toBeNull();
	});

	it('returns null for a 500 even when the body has collisions', () => {
		const e = new ApiError(500, 'Server error', { detail: { collisions: [collision] } });
		expect(collisionsFromApplyError(e)).toBeNull();
	});

	it('returns null for a plain Error', () => {
		expect(collisionsFromApplyError(new Error('boom'))).toBeNull();
	});

	it('returns null for a non-Error', () => {
		expect(collisionsFromApplyError('boom')).toBeNull();
	});
});

describe('collision helpers', () => {
	const at = (over: Record<string, unknown>) =>
		({
			output_path: '/out/a.mkv',
			existing_task_id: null,
			on_filesystem: false,
			reason: 'existing_task',
			existing_job_id: null,
			...over
		}) as any;

	it.each([
		['existing_task', 'queued/done in DB'],
		['on_disk', 'exists on disk'],
		['duplicate_in_request', 'duplicate within this apply']
	] as const)('labels %s', (reason, label) => {
		expect(collisionLabel(reason)).toBe(label);
	});

	it('suffixes only a path another job holds', () => {
		expect(collisionOwnerSuffix(at({ existing_job_id: 'job_someone_12345678' }), 'job_me')).toBe(' in job 12345678');
		expect(collisionOwnerSuffix(at({ existing_job_id: 'job_me' }), 'job_me')).toBe('');
		expect(collisionOwnerSuffix(at({}), 'job_me')).toBe('');
	});

	it('finds a cross-job collision', () => {
		expect(hasCrossJobCollision([at({ existing_job_id: 'job_other' })], 'job_me')).toBe(true);
		expect(hasCrossJobCollision([at({ existing_job_id: 'job_me' }), at({})], 'job_me')).toBe(false);
	});

	it('finds a duplicate within the apply', () => {
		expect(hasDuplicateInRequest([at({ reason: 'duplicate_in_request' })])).toBe(true);
		expect(hasDuplicateInRequest([at({ reason: 'on_disk' })])).toBe(false);
	});
});
