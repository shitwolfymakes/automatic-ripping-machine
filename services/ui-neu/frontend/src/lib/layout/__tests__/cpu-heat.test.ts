import { describe, it, expect } from 'vitest';
import { cpuHeat } from '../cpu-heat';

describe('cpuHeat', () => {
	it('is unremarkable below 70 degrees', () => {
		expect(cpuHeat(0)).toBeNull();
		expect(cpuHeat(69.9)).toBeNull();
	});
	it('is warm from 70 degrees', () => {
		expect(cpuHeat(70)).toBe('warm');
		expect(cpuHeat(84.9)).toBe('warm');
	});
	it('is hot from 85 degrees', () => {
		expect(cpuHeat(85)).toBe('hot');
		expect(cpuHeat(120)).toBe('hot');
	});
});
