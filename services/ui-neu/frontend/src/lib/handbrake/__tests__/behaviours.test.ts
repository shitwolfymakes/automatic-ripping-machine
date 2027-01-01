import { describe, it, expect } from 'vitest';
import type { SettingsGroup } from '$lib/types/api.gen';
import { behaviourSelects } from '../behaviours';

const field = (key: string, label: string, values: string[], labels: Record<string, string>) => ({
	key,
	group: 'Transcoding',
	tier: 'operator',
	label,
	help: '',
	type: 'enum',
	editable: true,
	enum_values: values,
	enum_labels: labels
});

const GROUP = {
	name: 'Transcoding',
	fields: [
		field('transcode_deinterlace', 'Deinterlacing', ['auto', 'always', 'off'], {
			auto: 'Automatic',
			always: 'Always',
			off: 'Off'
		}),
		field('transcode_hw_decode', 'Hardware decoding', ['auto', 'off'], { auto: 'Automatic', off: 'Off' }),
		field('transcode_ten_bit', '10-bit on a GPU without 10-bit', ['allow_8bit', 'require_10bit'], {
			allow_8bit: 'Encode at 8-bit',
			require_10bit: 'Wait for a 10-bit encoder'
		}),
		field('transcode_language_lists', 'Language lists', ['fill', 'leave'], {
			fill: 'Fill with preferences',
			leave: 'Leave as set'
		})
	]
} as SettingsGroup;

describe('behaviourSelects', () => {
	it('offers Inherit with the current global label first, then the values by their labels', () => {
		const [deinterlace, hwDecode] = behaviourSelects(GROUP, {
			transcode_deinterlace: 'always',
			transcode_hw_decode: 'auto',
			transcode_ten_bit: 'allow_8bit',
			transcode_language_lists: 'leave'
		});
		expect(deinterlace).toMatchObject({
			key: 'deinterlace',
			configKey: 'transcode_deinterlace',
			label: 'Deinterlacing'
		});
		expect(hwDecode.configKey).toBe('transcode_hw_decode');
		expect(deinterlace.options).toEqual([
			{ value: '', label: 'Inherit (Always)' },
			{ value: 'auto', label: 'Automatic' },
			{ value: 'always', label: 'Always' },
			{ value: 'off', label: 'Off' }
		]);
		expect(hwDecode.options[0]).toEqual({ value: '', label: 'Inherit (Automatic)' });
		expect(hwDecode.options).toHaveLength(3);
	});

	it('returns the four selects in order, the new two named after the global value', () => {
		const selects = behaviourSelects(GROUP, {
			transcode_hw_decode: 'auto',
			transcode_ten_bit: 'allow_8bit',
			transcode_language_lists: 'leave'
		});
		expect(selects.map((s) => s.key)).toEqual(['deinterlace', 'hw_decode', 'ten_bit', 'language_lists']);
		expect(selects.map((s) => s.configKey)).toEqual([
			'transcode_deinterlace',
			'transcode_hw_decode',
			'transcode_ten_bit',
			'transcode_language_lists'
		]);
		expect(selects[2].options[0]).toEqual({ value: '', label: 'Inherit (Encode at 8-bit)' });
		expect(selects[2].options.map((o) => o.value)).toEqual(['', 'allow_8bit', 'require_10bit']);
		expect(selects[3].options[0]).toEqual({ value: '', label: 'Inherit (Leave as set)' });
		expect(selects[3].options.map((o) => o.value)).toEqual(['', 'fill', 'leave']);
	});

	it('falls back to the raw values and a plain Inherit while the settings have not loaded', () => {
		const [deinterlace, hwDecode] = behaviourSelects(undefined, {});
		expect(deinterlace.options.map((o) => o.value)).toEqual(['', 'auto', 'always', 'off']);
		expect(deinterlace.options[0].label).toBe('Inherit');
		expect(hwDecode.options.map((o) => o.value)).toEqual(['', 'auto', 'off']);
	});
});
