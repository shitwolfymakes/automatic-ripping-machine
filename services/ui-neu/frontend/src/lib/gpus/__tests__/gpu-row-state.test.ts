import { describe, it, expect } from 'vitest';
import { gpuRowState, gpuVendorLabel } from '../gpu-row-state';

describe('gpuVendorLabel', () => {
	it('names the known vendors', () => {
		expect(gpuVendorLabel('nvenc')).toBe('NVENC');
		expect(gpuVendorLabel('qsv')).toBe('Quick Sync');
		expect(gpuVendorLabel('vaapi')).toBe('VAAPI');
	});

	it('upper-cases a vendor it does not know', () => {
		expect(gpuVendorLabel('amf')).toBe('AMF');
	});
});

const ids = (n: number) => Array.from({ length: n }, (_, i) => `t-${i}`);

describe('gpuRowState', () => {
	it('a disabled device reads disabled with the off dot, whatever it is running', () => {
		expect(gpuRowState({ enabled: false, max_concurrent_tasks: 2, active_task_ids: ids(1) })).toEqual({
			dot: 'off',
			label: 'disabled'
		});
	});

	it('an idle device is available', () => {
		expect(gpuRowState({ enabled: true, max_concurrent_tasks: 2, active_task_ids: [] })).toEqual({
			dot: 'ok',
			label: 'available'
		});
	});

	it('a missing task list counts as idle', () => {
		expect(gpuRowState({ enabled: true, max_concurrent_tasks: 1 })).toEqual({ dot: 'ok', label: 'available' });
	});

	it('a device with room left shows n / max with the ok dot', () => {
		expect(gpuRowState({ enabled: true, max_concurrent_tasks: 3, active_task_ids: ids(1) })).toEqual({
			dot: 'ok',
			label: '1 / 3 in use'
		});
	});

	it('a full device shows n / max with the warn dot', () => {
		expect(gpuRowState({ enabled: true, max_concurrent_tasks: 2, active_task_ids: ids(2) })).toEqual({
			dot: 'warn',
			label: '2 / 2 in use'
		});
	});

	it('shows the plain numbers when the limit was lowered under running work', () => {
		expect(gpuRowState({ enabled: true, max_concurrent_tasks: 2, active_task_ids: ids(3) })).toEqual({
			dot: 'warn',
			label: '3 / 2 in use'
		});
	});
});
