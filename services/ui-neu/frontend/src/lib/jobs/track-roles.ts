import type { TrackRole } from '$lib/types/api.gen';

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

/** The roles that place a title as something other than the feature or an episode. */
export const EXTRA_ROLES = [
	'extra',
	'trailer',
	'featurette',
	'deleted_scene',
	'behind_the_scenes',
	'interview',
	'short'
] as const satisfies readonly TrackRole[];

export type ExtraRole = (typeof EXTRA_ROLES)[number];

/** Label of an extra role, else null (main, episode, an unknown value). */
export function extraRoleLabel(role: string | null | undefined): string | null {
	return EXTRA_ROLES.find((r) => r === role) ? TRACK_ROLE_LABEL[role as ExtraRole] : null;
}
