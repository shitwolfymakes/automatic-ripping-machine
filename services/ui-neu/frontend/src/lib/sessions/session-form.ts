// What the session builder makes of its form: the field rules, the
// overrides field read as JSON, when the music tags show, and the create
// and update requests.
import type {
	MediaType,
	MusicCoverMaxSize,
	MusicCoverSize,
	MusicGenreLimit,
	MusicTagField,
	SessionCreateRequest,
	SessionUpdateRequest
} from '$lib/types/api.gen';
import type { ExtrasTemplates } from './extras-presets';
import { NAME_REQUIRED, type FieldErrors } from '$lib/ui/form-validation';

/** The builder's checked inputs, by element id, in form order. */
export const SESSION_FIELDS = { name: 'sb-name', rip: 'sb-rip', path: 'sb-path', overrides: 'sb-overrides' } as const;
export const SESSION_FIELD_ORDER: string[] = Object.values(SESSION_FIELDS);

/** The remove-raw checkbox and its help line. */
export const REMOVE_RAW_ID = 'sb-remove-raw';
export const REMOVE_RAW_HELP_ID = 'sb-remove-raw-help';

/** The builder's fields in the field docs registry. */
export const FIELD_IDS = {
	name: 'form.session.name',
	media_type: 'form.session.media_type',
	rip_preset: 'form.session.rip_preset',
	transcode_preset: 'form.session.transcode_preset',
	output_path: 'form.session.output_path',
	extras: 'form.session.extras',
	versions: 'form.session.versions',
	overrides: 'form.session.overrides',
	remove_raw: 'form.session.remove_raw_on_complete',
	music_tags: 'form.session.music_tags',
	cover_size: 'form.session.cover_size',
	cover_max_size: 'form.session.cover_max_size',
	genre_limit: 'form.session.genre_limit',
	genre_min_usage: 'form.session.genre_min_usage'
} as const;

export const RIP_PRESET_REQUIRED = 'Choose a rip preset';
export const OUTPUT_PATH_REQUIRED = 'Output path is required';
export const OVERRIDES_INVALID = 'Invalid JSON in overrides field';

/** The builder's inputs as typed, before the overrides text is parsed. */
export interface SessionInputs {
	name: string;
	ripId: string;
	template: string;
	overridesText: string;
}

function overridesValid(text: string): boolean {
	try {
		parseOverrides(text);
		return true;
	} catch {
		return false;
	}
}

/** The required fields left empty and an overrides text that is not JSON, each keyed by its input's id. */
export function sessionErrors(inputs: SessionInputs): FieldErrors {
	const errors: FieldErrors = {};
	if (!inputs.name) errors[SESSION_FIELDS.name] = NAME_REQUIRED;
	if (!inputs.ripId) errors[SESSION_FIELDS.rip] = RIP_PRESET_REQUIRED;
	if (!inputs.template) errors[SESSION_FIELDS.path] = OUTPUT_PATH_REQUIRED;
	if (!overridesValid(inputs.overridesText)) errors[SESSION_FIELDS.overrides] = OVERRIDES_INVALID;
	return errors;
}

/** The overrides field's value: null when it is blank, its JSON
 * otherwise. Throws a SyntaxError when the text is not JSON. */
export function parseOverrides(text: string): Record<string, unknown> | null {
	return text.trim() ? JSON.parse(text) : null;
}

/** The builder's form, as the requests read it. */
export interface SessionForm {
	name: string;
	mediaType: MediaType;
	ripId: string;
	/** The transcode preset's id, or '' for none. */
	tcId: string;
	template: string;
	/** The extras templates of a movie or TV session; null for any other media type. */
	extras: ExtrasTemplates | null;
	/** One version per film (true) or every version (false). */
	oneVersion: boolean;
	overrides: Record<string, unknown> | null;
	/** The tags a music session writes; ignored for any other media type. */
	musicTags: MusicTagField[];
	/** The cover size a music session embeds; ignored for any other media type. */
	coverSize: MusicCoverSize;
	/** The largest cover file a music session embeds; ignored for any other media type. */
	coverMaxSize: MusicCoverMaxSize;
	/** How many genres a music session writes; ignored for any other media type. */
	genreLimit: MusicGenreLimit;
	/** The percent of the top genre's votes a genre needs to be written; ignored for any other media type. */
	genreMinUsage: number;
	/** Remove the job's raw files once this session finishes it. */
	removeRaw: boolean;
}

/** Whether the builder offers the music file tags: a music session that
 * encodes, since a rip-only session writes no tags. */
export function showsMusicTags(mediaType: MediaType, tcId: string): boolean {
	return mediaType === 'music' && tcId !== '';
}

/** Whether the builder offers a setting of one music tag: the music tags
 * show and `tag` is one of them. */
function showsTagSetting(
	mediaType: MediaType,
	tcId: string,
	musicTags: readonly MusicTagField[],
	tag: MusicTagField
): boolean {
	return showsMusicTags(mediaType, tcId) && musicTags.includes(tag);
}

/** Whether the builder offers the cover size: the music tags show and the
 * cover is one of them. */
export function showsCoverSize(mediaType: MediaType, tcId: string, musicTags: readonly MusicTagField[]): boolean {
	return showsTagSetting(mediaType, tcId, musicTags, 'cover');
}

/** Whether the builder offers the genre count: the music tags show and the
 * genre is one of them. */
export function showsGenreLimit(mediaType: MediaType, tcId: string, musicTags: readonly MusicTagField[]): boolean {
	return showsTagSetting(mediaType, tcId, musicTags, 'genre');
}

/** The music-only fields of the requests. */
function musicFields(form: SessionForm) {
	return {
		music_tag_fields: form.musicTags,
		music_cover_size: form.coverSize,
		music_cover_max_size: form.coverMaxSize,
		music_genre_limit: form.genreLimit,
		music_genre_min_usage: form.genreMinUsage
	};
}

/** The update request for the form. It leaves out media_type, which
 * can't change on edit: the update schema has no such field, so it is
 * not sent rather than left for the backend to drop. The music fields go
 * only with a music session; the backend refuses them on any other. */
export function sessionUpdate(form: SessionForm) {
	return {
		name: form.name,
		rip_preset_id: form.ripId,
		transcode_preset_id: form.tcId || null,
		output_path_template: form.template,
		...(form.extras ? { extras_templates: form.extras } : {}),
		tick_one_version: form.oneVersion,
		overrides_json: form.overrides,
		remove_raw_on_complete: form.removeRaw,
		...(form.mediaType === 'music' ? musicFields(form) : {})
	} satisfies SessionUpdateRequest;
}

/** The create request for the form: the update's fields and the media
 * type. */
export function sessionCreate(form: SessionForm): SessionCreateRequest {
	return { ...sessionUpdate(form), media_type: form.mediaType };
}
