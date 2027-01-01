import { describe, expect, it } from 'vitest';
import spec from '../../../../../openapi.snapshot.json';
import {
	EXTRA_ROLES,
	TRACK_ROLE_LABEL,
	autoChoiceLabel,
	categoryChoices,
	categoryEdit,
	extraRoleLabel
} from '../track-roles';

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

	it('lists the named extra kinds first and the catch-all last', () => {
		expect(EXTRA_ROLES[0]).toBe('trailer');
		expect(EXTRA_ROLES[EXTRA_ROLES.length - 1]).toBe('extra');
	});
});

describe('categoryChoices', () => {
	it('offers the feature, then every extra role in order, on a film', () => {
		expect(categoryChoices(false)).toEqual(['main', ...EXTRA_ROLES]);
	});

	it('offers Episode in place of the feature on a TV show', () => {
		expect(categoryChoices(true)).toEqual(['episode', ...EXTRA_ROLES]);
	});
});

describe('autoChoiceLabel', () => {
	it('names the category the automatic sources give', () => {
		expect(autoChoiceLabel('trailer', false)).toBe('Auto (Trailer)');
	});

	it('names nothing under a pick, whose category is the pick itself', () => {
		expect(autoChoiceLabel('trailer', true)).toBe('Auto');
	});

	it.each([null, undefined])('names nothing when the API gave no category (%s)', (category) => {
		expect(autoChoiceLabel(category, false)).toBe('Auto');
	});
});

describe('categoryEdit', () => {
	it('sets the role for a pick', () => {
		expect(categoryEdit('featurette')).toEqual({ role: 'featurette' });
	});

	it('reverts the manual role for Auto', () => {
		expect(categoryEdit('auto')).toEqual({ revert_fields: ['role'] });
	});
});
