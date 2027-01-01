import { describe, it, expect } from 'vitest';
import { canNameVersion, editionEdit } from '$lib/jobs/edition';
import { bladeRunnerTracks } from '../../__fixtures__/version-sets';

const byRef = (ref: string) => {
	const tracks = bladeRunnerTracks();
	return { track: tracks.find((t) => t.source_ref === ref)!, tracks };
};

describe('canNameVersion', () => {
	it('is true for an alternate and for an edition', () => {
		for (const ref of ['00334.mpls:2', '00342.mpls', '00400.mpls']) {
			const { track, tracks } = byRef(ref);
			expect(canNameVersion(track, tracks)).toBe(true);
		}
	});

	it('is true for the pick its alternates point at', () => {
		const { track, tracks } = byRef('00334.mpls:1');
		expect(canNameVersion(track, tracks)).toBe(true);
	});

	it('is true for a title that already carries a name', () => {
		const { track, tracks } = byRef('00095.mpls');
		expect(canNameVersion({ ...track, edition: 'Theatrical' }, tracks)).toBe(true);
	});

	it('is true for a title whose name the operator cleared', () => {
		const { track, tracks } = byRef('00095.mpls');
		expect(canNameVersion({ ...track, edition: '', identity_provenance: { edition: 'manual' } }, tracks)).toBe(true);
	});

	it('is false for a lone title and for a copy of an extra', () => {
		for (const ref of ['00095.mpls', '00102.mpls', '00103.mpls']) {
			const { track, tracks } = byRef(ref);
			expect(canNameVersion(track, tracks)).toBe(false);
		}
	});
});

describe('editionEdit', () => {
	it('saves the trimmed name', () => {
		expect(editionEdit(" Director's Cut ")).toEqual({ edition: "Director's Cut" });
	});

	it('reverts the name when the text is blank', () => {
		expect(editionEdit('   ')).toEqual({ revert_fields: ['edition'] });
	});
});
