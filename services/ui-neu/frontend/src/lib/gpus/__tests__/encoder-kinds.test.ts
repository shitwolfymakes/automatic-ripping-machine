import { describe, it, expect } from 'vitest';
import { encoderIdKind, encoderKindLabel, probeFailures } from '../encoder-kinds';

describe('encoderKindLabel', () => {
	it('upper-cases a kind and spells out the 10-bit variant', () => {
		expect(encoderKindLabel('h265')).toBe('H265');
		expect(encoderKindLabel('h265_10')).toBe('H265 10-bit');
		expect(encoderKindLabel('av1_10')).toBe('AV1 10-bit');
	});
});

describe('encoderIdKind', () => {
	it('drops the vendor prefix and maps the 10-bit suffix', () => {
		expect(encoderIdKind('nvenc_h265_10bit')).toBe('h265_10');
		expect(encoderIdKind('qsv_av1')).toBe('av1');
	});
});

describe('probeFailures', () => {
	it('labels each failure and keeps the last segment of the reason', () => {
		expect(probeFailures({ nvenc_h265_10bit: 'a | b | unsupported device' })).toEqual([
			{ id: 'nvenc_h265_10bit', label: 'H265 10-bit', reason: 'unsupported device', isFault: false }
		]);
	});

	it('cuts a long reason to 120 characters and sorts by id', () => {
		const out = probeFailures({ qsv_h265: 'x'.repeat(200), nvenc_av1: 'AV1 not supported' });
		expect(out.map((f) => f.id)).toEqual(['nvenc_av1', 'qsv_h265']);
		expect(out[1].reason).toHaveLength(120);
	});

	it('says a device cannot encode a codec instead of quoting ffmpeg', () => {
		// As stored for a GPU without an AV1 encoder: Mesa's notice first, then the cause, cut off mid-list.
		const stored =
			'Failed to create /home/arm for shader cache (Permission denied)---disabling. | ' +
			'[av1_vaapi @ 0x56642f233d00] No usable encoding entrypoint found for profile VAProfileAV1Profile0 (32). | ' +
			'[vf#0:0 @ 0x56642f2abdc0] Task finished with error code: -38 (Function not implemented) |';
		expect(probeFailures({ vaapi_av1: stored })[0].reason).toBe('not supported by this GPU');
		expect(
			probeFailures({ vaapi_h265: '[hevc_vaapi @ 0x5f] No usable encoding profile found. | Could not open' })[0].reason
		).toBe('not supported by this GPU');
	});

	it("prefers the encoder's own line to the ffmpeg errors that follow from it", () => {
		const stored =
			'[hevc_vaapi @ 0x5f] Hardware does not support encoding at size 320x240. | ' +
			'[out#0/matroska @ 0x5b] Nothing was written into output file';
		expect(probeFailures({ vaapi_h265: stored })[0].reason).toBe('Hardware does not support encoding at size 320x240.');
	});

	it('skips the empty end of a reason that was cut off', () => {
		expect(probeFailures({ qsv_av1: 'a | no device |' })[0].reason).toBe('no device');
	});

	it('is a fault unless the GPU has no such encoder or only lacks the 10-bit one', () => {
		const out = probeFailures({
			vaapi_av1: 'No usable encoding entrypoint found',
			vaapi_h265: 'a | context is lost',
			qsv_av1_10bit: 'no device'
		});
		expect(Object.fromEntries(out.map((f) => [f.id, f.isFault]))).toEqual({
			vaapi_av1: false,
			vaapi_h265: true,
			qsv_av1_10bit: false
		});
	});

	it('copes with a failure that gave no output', () => {
		expect(probeFailures({ vaapi_h264: '' })[0].reason).toBe('');
	});

	it('returns nothing for an empty map', () => {
		expect(probeFailures({})).toEqual([]);
	});
});
