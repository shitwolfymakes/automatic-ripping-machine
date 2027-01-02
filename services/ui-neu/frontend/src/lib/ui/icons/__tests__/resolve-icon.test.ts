import { describe, it, expect } from 'vitest';
import { ARM_PACK } from '../arm-pack';
import type { IconName } from '../icon-names';
import type { IconPack } from '../icon-pack';
import { MATERIAL_PACK } from '../material-pack';
import { resolveIcon } from '../resolve-icon';

const fixture: IconPack<IconName> = {
	id: 'fixture',
	style: { viewBox: '0 0 16 16', fill: 'currentColor' },
	icons: { check: { outline: '<path d="M1 1"/>' }, x: { outline: '<path d="M2 2"/>' } }
};

describe('resolveIcon', () => {
	it('falls back to the Material pack', () => {
		expect(resolveIcon('check', undefined)).toEqual({
			markup: MATERIAL_PACK.icons.check.outline,
			style: MATERIAL_PACK.style
		});
	});

	it('prefers our own pack to Material', () => {
		expect(resolveIcon('rip', undefined)).toEqual({ markup: ARM_PACK.icons.rip?.outline, style: ARM_PACK.style });
	});

	it('prefers the scheme pack to both', () => {
		expect(resolveIcon('check', fixture)).toEqual({ markup: '<path d="M1 1"/>', style: fixture.style });
	});

	it('uses the winning pack outline when it has no filled form', () => {
		expect(resolveIcon('x', fixture, true).markup).toBe('<path d="M2 2"/>');
	});

	it('uses the filled form when the winning pack draws one', () => {
		expect(resolveIcon('warning', undefined, true).markup).toBe(MATERIAL_PACK.icons.warning.filled);
	});

	it('falls through a scheme pack that lacks the name', () => {
		expect(resolveIcon('bell', fixture)).toEqual({
			markup: MATERIAL_PACK.icons.bell.outline,
			style: MATERIAL_PACK.style
		});
	});
});
