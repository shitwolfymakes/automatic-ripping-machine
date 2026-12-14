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
			{ id: 'nvenc_h265_10bit', label: 'H265 10-bit', reason: 'unsupported device' }
		]);
	});

	it('cuts a long reason to 120 characters and sorts by id', () => {
		const out = probeFailures({ qsv_h265: 'x'.repeat(200), nvenc_av1: 'AV1 not supported' });
		expect(out.map((f) => f.id)).toEqual(['nvenc_av1', 'qsv_h265']);
		expect(out[1].reason).toHaveLength(120);
	});

	it('returns nothing for an empty map', () => {
		expect(probeFailures({})).toEqual([]);
	});
});
