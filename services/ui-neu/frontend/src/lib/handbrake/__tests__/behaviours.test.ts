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
		field('transcode_hw_decode', 'Hardware decoding', ['auto', 'off'], { auto: 'Automatic', off: 'Off' })
	]
} as SettingsGroup;

describe('behaviourSelects', () => {
	it('offers Inherit with the current global label first, then the values by their labels', () => {
		const [deinterlace, hwDecode] = behaviourSelects(GROUP, {
			transcode_deinterlace: 'always',
			transcode_hw_decode: 'auto'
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

	it('falls back to the raw values and a plain Inherit while the settings have not loaded', () => {
		const [deinterlace, hwDecode] = behaviourSelects(undefined, {});
		expect(deinterlace.options.map((o) => o.value)).toEqual(['', 'auto', 'always', 'off']);
		expect(deinterlace.options[0].label).toBe('Inherit');
		expect(hwDecode.options.map((o) => o.value)).toEqual(['', 'auto', 'off']);
	});
});
