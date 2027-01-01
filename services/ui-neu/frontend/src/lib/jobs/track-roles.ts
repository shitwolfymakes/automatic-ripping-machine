import type { TrackEditRequest, TrackRole } from '$lib/types/api.gen';

/** The label of every track role; the Record type makes a role the API adds a
 * compile error until it is labelled here. */
export const TRACK_ROLE_LABEL: Record<TrackRole, string> = {
	main: 'Main feature',
	episode: 'Episode',
	trailer: 'Trailer',
	featurette: 'Featurette',
	deleted_scene: 'Deleted scene',
	behind_the_scenes: 'Behind the scenes',
	interview: 'Interview',
	short: 'Short',
	extra: 'Extra'
};

/** The roles that place a title as something other than the feature or an episode, in menu order: the named
 * kinds first, the catch-all last. Same order as the backend's `EXTRA_ROLES`. */
export const EXTRA_ROLES = [
	'trailer',
	'featurette',
	'deleted_scene',
	'behind_the_scenes',
	'interview',
	'short',
	'extra'
] as const satisfies readonly TrackRole[];

export type ExtraRole = (typeof EXTRA_ROLES)[number];

/** Label of an extra role, else null (main, episode, an unknown value). */
export function extraRoleLabel(role: string | null | undefined): string | null {
	return EXTRA_ROLES.find((r) => r === role) ? TRACK_ROLE_LABEL[role as ExtraRole] : null;
}

/** The categories an operator can give a title, in menu order; a TV show offers Episode in place of Main feature. */
export function categoryChoices(isTv: boolean): TrackRole[] {
	return [isTv ? 'episode' : 'main', ...EXTRA_ROLES];
}

/** The label of the Auto choice. It names the category the automatic sources give only while they decide it:
 * under an operator's pick the title's category is the pick, which says nothing of what Auto would give. */
export function autoChoiceLabel(category: TrackRole | null | undefined, picked: boolean): string {
	return category && !picked ? `Auto (${TRACK_ROLE_LABEL[category]})` : 'Auto';
}

/** The edit that sets a title's category: a pick, or `auto` to hand the choice back to the automatic sources. */
export function categoryEdit(value: string): Pick<TrackEditRequest, 'role' | 'revert_fields'> {
	return value === 'auto' ? { revert_fields: ['role'] } : { role: value as TrackRole };
}
