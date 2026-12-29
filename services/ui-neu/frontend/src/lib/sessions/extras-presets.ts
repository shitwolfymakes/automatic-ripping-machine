// The extras templates of a movie or TV session and the two presets the editor offers for them. The preset strings
// come from the backend (GET /api/naming/extras-presets); this only matches and moves them.
import type { ExtrasPresetSet, ExtrasPresetsResponse } from '$lib/types/api.gen';

/** One path template per extra role, keyed by the role's value. */
export type ExtrasTemplates = Record<string, string>;

export type ExtrasPresetName = 'folders' | 'suffix';

/** The media types whose sessions carry extras templates. */
export type ExtrasMediaType = keyof ExtrasPresetsResponse;

export function hasExtras(mediaType: string): mediaType is ExtrasMediaType {
	return mediaType === 'movie' || mediaType === 'tv';
}

/** The presets that fit a session of this media type with or without a transcode preset. */
export function presetSet(
	presets: ExtrasPresetsResponse,
	mediaType: ExtrasMediaType,
	hasTranscodePreset: boolean
): ExtrasPresetSet {
	const variants = presets[mediaType];
	return hasTranscodePreset ? variants.transcode : variants.rip_only;
}

/** The preset a role's template is exactly, or null for a template of the operator's own. */
export function matchingPreset(role: string, template: string, set: ExtrasPresetSet): ExtrasPresetName | null {
	if (template === set.folders[role]) return 'folders';
	if (template === set.suffix[role]) return 'suffix';
	return null;
}

/** The extras roles in the order the presets list them. */
export function extrasRoles(set: ExtrasPresetSet): string[] {
	return Object.keys(set.folders);
}

/** Every role on the same preset. */
export function allOnPreset(set: ExtrasPresetSet, name: ExtrasPresetName): ExtrasTemplates {
	return { ...set[name] };
}

/** The templates after the session gains or loses its transcode preset: each one still on a preset moves to the
 * same preset of the new variant, and one the operator wrote stays as it is. */
export function switchVariant(
	templates: ExtrasTemplates,
	presets: ExtrasPresetsResponse,
	mediaType: ExtrasMediaType,
	hadTranscodePreset: boolean,
	hasTranscodePreset: boolean
): ExtrasTemplates {
	if (hadTranscodePreset === hasTranscodePreset) return templates;
	const from = presetSet(presets, mediaType, hadTranscodePreset);
	const to = presetSet(presets, mediaType, hasTranscodePreset);
	return Object.fromEntries(
		Object.entries(templates).map(([role, template]) => {
			const name = matchingPreset(role, template, from);
			return [role, name ? to[name][role] : template];
		})
	);
}
