import { describe, it, expect } from 'vitest';
import { canRetryTask, canStopTask } from '../task-actions';

describe('canStopTask', () => {
	it.each([
		['in_progress', null, true],
		['in_progress', 'gpu', true],
		['queued', 'cpu', true],
		['queued', null, false],
		['done', 'gpu', false],
		['failed', null, false],
		['cancelled', null, false]
	] as const)('a %s task with pool %s: %s', (status, pool, expected) => {
		expect(canStopTask({ status, pool })).toBe(expected);
	});
});

describe('canRetryTask', () => {
	it.each([
		['failed', true],
		['cancelled', true],
		['queued', false],
		['in_progress', false],
		['done', false]
	] as const)('a %s task: %s', (status, expected) => {
		expect(canRetryTask({ status })).toBe(expected);
	});
});
