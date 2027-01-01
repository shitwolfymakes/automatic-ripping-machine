import type { ExtrasPresetSet, ExtrasPresetsResponse } from '$lib/types/api.gen';

const FOLDERS: Record<string, string> = {
	trailer: 'Trailers',
	featurette: 'Featurettes',
	deleted_scene: 'Deleted Scenes',
	behind_the_scenes: 'Behind The Scenes',
	interview: 'Interviews',
	short: 'Shorts',
	extra: 'Other'
};
const SUFFIXES: Record<string, string> = {
	trailer: '-trailer',
	featurette: '-featurette',
	deleted_scene: '-deleted',
	behind_the_scenes: '-behindthescenes',
	interview: '-interview',
	short: '-short',
	extra: '-other'
};

function set(parent: string, withPreset: boolean): ExtrasPresetSet {
	const tail = withPreset ? ' - {transcode_slug}' : '';
	const ext = withPreset ? '.{ext}' : '.mkv';
	return {
		folders: Object.fromEntries(
			Object.entries(FOLDERS).map(([r, f]) => [r, `${parent}/${f}/{extra_title}${tail}${ext}`])
		),
		suffix: Object.fromEntries(
			Object.entries(SUFFIXES).map(([r, s]) => [r, `${parent}/{extra_title}${tail}${s}${ext}`])
		)
	};
}

/** The backend's presets, as GET /api/naming/extras-presets serves them. */
export const EXTRAS_PRESETS: ExtrasPresetsResponse = {
	movie: { transcode: set('{title} ({year?})', true), rip_only: set('{title} ({year?})', false) },
	tv: { transcode: set('{show} ({year?})', true), rip_only: set('{show} ({year?})', false) }
};
