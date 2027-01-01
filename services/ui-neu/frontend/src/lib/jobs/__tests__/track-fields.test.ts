import { describe, it, expect } from 'vitest';
import { handSetTrackCount, trackSizeBytes, trackSizeLabel } from '../track-fields';
import { createTrack } from '../../__fixtures__/job';

describe('trackSizeLabel', () => {
	it('formats actual size_bytes when present', () => {
		const t = createTrack({ size_bytes: 1048576, expected_size_bytes: 2097152 });
		expect(trackSizeLabel(t)).toBe('1 MB');
	});

	it('prefixes expected size with ~ when actual is null', () => {
		const t = createTrack({ size_bytes: null, expected_size_bytes: 2097152 });
		expect(trackSizeLabel(t)).toBe('~2 MB');
	});

	it('returns a dash when neither is present', () => {
		const t = createTrack({ size_bytes: null, expected_size_bytes: null });
		expect(trackSizeLabel(t)).toBe('-');
	});
});

describe('handSetTrackCount', () => {
	it('is 0 for no tracks', () => {
		expect(handSetTrackCount([])).toBe(0);
	});

	it('counts a track whose episode number was set by hand', () => {
		const t = createTrack({ identity_provenance: { episode_number: 'manual' } });
		expect(handSetTrackCount([t])).toBe(1);
	});

	it('counts a track whose role was set by hand', () => {
		const t = createTrack({ identity_provenance: { role: 'manual' } });
		expect(handSetTrackCount([t])).toBe(1);
	});

	it('counts a track once when both fields were set by hand', () => {
		const t = createTrack({ identity_provenance: { episode_number: 'manual', role: 'manual' } });
		expect(handSetTrackCount([t])).toBe(1);
	});

	it('ignores tracks with non-manual or missing provenance', () => {
		const t = createTrack({ identity_provenance: { episode_number: 'auto', role: 'auto' } });
		expect(handSetTrackCount([t, createTrack()])).toBe(0);
	});
});

describe('trackSizeBytes', () => {
	it('prefers the ripped size, falls back to the estimate, and is null with neither', () => {
		expect(trackSizeBytes({ size_bytes: 5, expected_size_bytes: 9 })).toEqual({ bytes: 5, estimated: false });
		expect(trackSizeBytes({ size_bytes: null, expected_size_bytes: 9 })).toEqual({ bytes: 9, estimated: true });
		expect(trackSizeBytes({ size_bytes: null, expected_size_bytes: null })).toBeNull();
	});
});
