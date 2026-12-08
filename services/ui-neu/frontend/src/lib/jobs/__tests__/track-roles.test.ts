import { describe, expect, it } from 'vitest';
import spec from '../../../../../openapi.snapshot.json';
import { EXTRA_ROLES, TRACK_ROLE_LABEL, extraRoleLabel } from '../track-roles';

const apiRoles: string[] = (spec as { components: { schemas: { TrackRole: { enum: string[] } } } }).components.schemas
	.TrackRole.enum;

describe('track role labels', () => {
	it('labels every role the API knows', () => {
		expect(Object.keys(TRACK_ROLE_LABEL).sort()).toEqual([...apiRoles].sort());
		for (const label of Object.values(TRACK_ROLE_LABEL)) expect(label).not.toBe('');
	});

	it('lists every role except main and episode as an extra role', () => {
		expect([...EXTRA_ROLES].sort()).toEqual(apiRoles.filter((r) => r !== 'main' && r !== 'episode').sort());
	});

	it.each([
		['deleted_scene', 'Deleted scene'],
		['behind_the_scenes', 'Behind the scenes']
	])('gives %s a human label', (role, label) => {
		expect(extraRoleLabel(role)).toBe(label);
	});

	it.each(['main', 'episode', 'nonsense', '', null, undefined])('has no extra label for %s', (role) => {
		expect(extraRoleLabel(role)).toBeNull();
	});
});
