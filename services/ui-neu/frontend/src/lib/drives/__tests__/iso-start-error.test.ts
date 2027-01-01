import { describe, it, expect } from 'vitest';
import { ApiError } from '$lib/api/client';
import { isoStartErrorLink } from '../iso-start-error';

const LIMIT =
	'The ISO rip limit is reached (1 at a time). Wait for the current rip to finish or raise the limit in Settings > Ripping.';

describe('isoStartErrorLink', () => {
	it('links the ISO rip limit to its setting', () => {
		expect(isoStartErrorLink(new ApiError(409, LIMIT, { detail: LIMIT }))).toEqual({
			href: '/settings#Ripping/max_parallel_iso_rips',
			label: 'Change the limit in Settings'
		});
	});

	it.each([
		['another 409', new ApiError(409, 'This ISO is already being ripped.', null)],
		['the same words on another status', new ApiError(500, LIMIT, null)],
		['a plain error', new Error(LIMIT)],
		['no error', null]
	])('gives no link for %s', (_, e) => {
		expect(isoStartErrorLink(e)).toBeNull();
	});
});
