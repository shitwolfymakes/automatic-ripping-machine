import { describe, it, expect } from 'vitest';
import {
	numberInputText,
	onOffLabel,
	overrideChoice,
	parseOverrideChoice,
	parsePrescanInput,
	parseRipMethodChoice,
	parseRipSpeed,
	PRESCAN_FIELDS,
	prescanInputTexts,
	RIP_METHOD_LABELS,
	RIP_METHODS,
	ripMethodChoice
} from '../settings';

describe('prescanInputTexts', () => {
	it('shows a blank input when there is no drive', () => {
		expect(prescanInputTexts(undefined)).toEqual({ prescan_timeout: '', scan_idle_timeout_seconds: '' });
	});

	it('shows the override as text', () => {
		expect(prescanInputTexts({ prescan_timeout: 600, scan_idle_timeout_seconds: 90 })).toEqual({
			prescan_timeout: '600',
			scan_idle_timeout_seconds: '90'
		});
	});

	it('shows null as blank and 0 as 0', () => {
		expect(prescanInputTexts({ prescan_timeout: null, scan_idle_timeout_seconds: null })).toEqual({
			prescan_timeout: '',
			scan_idle_timeout_seconds: ''
		});
		expect(prescanInputTexts({ prescan_timeout: 0 })).toMatchObject({ prescan_timeout: '0' });
	});
});

describe('PRESCAN_FIELDS', () => {
	it('lists the scan time limit and the scan idle limit, the prescan settings the ripper reads', () => {
		expect(PRESCAN_FIELDS.map((f) => [f.key, f.label])).toEqual([
			['prescan_timeout', 'Scan time limit'],
			['scan_idle_timeout_seconds', 'Scan idle limit']
		]);
	});

	it('gives each field a min below its max', () => {
		for (const f of PRESCAN_FIELDS) expect(f.min).toBeLessThan(f.max);
	});
});

describe('parseRipSpeed', () => {
	it.each([[''], ['   '], [null], [undefined]])('reads %j as null (clear the speed)', (raw) => {
		expect(parseRipSpeed(raw)).toBeNull();
	});

	it('reads a number that is not a string', () => {
		expect(parseRipSpeed(8)).toBe(8);
	});

	it('accepts 1 and 99 and rejects 0 and 100', () => {
		expect(parseRipSpeed('1')).toBe(1);
		expect(parseRipSpeed('99')).toBe(99);
		expect(parseRipSpeed('0')).toBeUndefined();
		expect(parseRipSpeed('100')).toBeUndefined();
	});

	it('rejects text that is not a number', () => {
		expect(parseRipSpeed('abc')).toBeUndefined();
	});

	it('trims the input and keeps the leading digits like parseInt', () => {
		expect(parseRipSpeed(' 12 ')).toBe(12);
		expect(parseRipSpeed('12abc')).toBe(12);
	});
});

describe('parsePrescanInput', () => {
	const range = { min: 10, max: 500 };

	it('reads a blank input as null that is not the default', () => {
		expect(parsePrescanInput('', range, 128)).toEqual({ value: null, matchesDefault: false });
	});

	it('keeps an in-range number that is not the default', () => {
		expect(parsePrescanInput('64', range, 128)).toEqual({ value: 64, matchesDefault: false });
	});

	it('stores a value equal to the default as null', () => {
		expect(parsePrescanInput('128', range, 128)).toEqual({ value: null, matchesDefault: true });
	});

	it('keeps the number when there is no default', () => {
		expect(parsePrescanInput('64', range, undefined)).toEqual({
			value: 64,
			matchesDefault: false
		});
	});

	it('rejects a number below min, above max, or text', () => {
		expect(parsePrescanInput('9', range, 128)).toBeUndefined();
		expect(parsePrescanInput('501', range, 128)).toBeUndefined();
		expect(parsePrescanInput('abc', range, 128)).toBeUndefined();
	});
});

describe('numberInputText', () => {
	it('writes a number as text, 0 included', () => {
		expect(numberInputText(12)).toBe('12');
		expect(numberInputText(0)).toBe('0');
	});

	it('writes null and undefined as blank', () => {
		expect(numberInputText(null)).toBe('');
		expect(numberInputText(undefined)).toBe('');
	});
});

describe('override choices', () => {
	it('shows a stored override as On or Off and no override as the default', () => {
		expect(overrideChoice(true)).toBe('on');
		expect(overrideChoice(false)).toBe('off');
		expect(overrideChoice(null)).toBe('');
		expect(overrideChoice(undefined)).toBe('');
	});

	it('saves On and Off as booleans and the default as null, which clears the override', () => {
		expect(parseOverrideChoice('on')).toBe(true);
		expect(parseOverrideChoice('off')).toBe(false);
		expect(parseOverrideChoice('')).toBeNull();
	});

	it('names the global value the default option follows', () => {
		expect(onOffLabel(true)).toBe('On');
		expect(onOffLabel(false)).toBe('Off');
	});
});

describe('rip method choices', () => {
	it('lists the methods with the names the drive card and job page share', () => {
		expect(RIP_METHODS).toEqual(['auto', 'mkv_all', 'per_title']);
		expect(RIP_METHOD_LABELS).toEqual({ auto: 'Auto', mkv_all: 'Always full disc', per_title: 'Always per title' });
	});

	it('shows a stored method as itself and no override as the default', () => {
		expect(ripMethodChoice('mkv_all')).toBe('mkv_all');
		expect(ripMethodChoice(null)).toBe('');
		expect(ripMethodChoice(undefined)).toBe('');
	});

	it('saves a method as itself and the default, or anything unknown, as null, which clears the override', () => {
		expect(parseRipMethodChoice('per_title')).toBe('per_title');
		expect(parseRipMethodChoice('auto')).toBe('auto');
		expect(parseRipMethodChoice('')).toBeNull();
		expect(parseRipMethodChoice('sometimes')).toBeNull();
	});
});
