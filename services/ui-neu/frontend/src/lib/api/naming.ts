import type { ExtrasPresetsResponse } from '$lib/types/api.gen';
import { get } from './client';

/** The session editor's Folders and Suffix presets for the extras templates, as the backend defines them. */
export function fetchExtrasPresets(): Promise<ExtrasPresetsResponse> {
	return get<ExtrasPresetsResponse>('/api/naming/extras-presets');
}
