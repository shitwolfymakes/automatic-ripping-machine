// Which HandBrake base presets an encoder can run on. Mirrors the backend's base_mismatch_issue: a profile
// can run when its base preset encodes with at least one family its encoder can resolve to. Pure functions.

import type { HandbrakeSchemaSlimView } from '$lib/types/api.gen';
import type { FieldErrors } from '$lib/ui/form-validation';
import { settingsCount, showTabs, type Draft } from './draft';
import { reachableFamilies } from './encoder-cards';

export const BASE_MISMATCH =
	'This base preset does not encode with the chosen encoder. Choose another base preset or encoder, or None.';

export const MISSING_BASE = 'Choose a base preset or change a setting.';

// The preset's own encoder and the ffmpeg encoders fit every base, and so does no base. The backend judges a
// name this HandBrake build does not have.
function baseFits(
	schema: HandbrakeSchemaSlimView,
	encoder: string,
	name: string | null,
	familyBases: Record<string, string> | null
): boolean {
	const families = reachableFamilies(encoder, null, schema, null);
	const served = name === null ? undefined : schema.base_families[name];
	if (served === undefined || families.length === 0) return true;
	return families.some((f) => served.includes(f) || f in (familyBases ?? {}));
}

/** The built-in presets the draft's encoder cannot run on. */
export function unfitBases(d: Draft, schema: HandbrakeSchemaSlimView | null): string[] {
	if (!schema) return [];
	return schema.builtin_names.filter(
		(name) => !baseFits(schema, d.encoder, name, name === d.preset_ref ? d.family_bases : null)
	);
}

/** The error on the base preset input `id` while the draft's encoder cannot run on the draft's base. */
export function baseErrors(id: string, d: Draft, schema: HandbrakeSchemaSlimView | null): FieldErrors {
	if (!schema || d.tool !== 'handbrake') return {};
	return baseFits(schema, d.encoder, d.preset_ref, d.family_bases) ? {} : { [id]: BASE_MISMATCH };
}

/** The error on the base preset input `id` while the draft gives HandBrake neither a base preset nor settings. */
export function missingBaseErrors(id: string, d: Draft): FieldErrors {
	return showTabs(d) && d.preset_ref === null && settingsCount(d.settings) === 0 ? { [id]: MISSING_BASE } : {};
}
