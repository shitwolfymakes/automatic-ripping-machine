// The transcode preset sidebar's editable draft and the request bodies it saves as.
// Pure functions; the sidebar component does the I/O.

import type {
	ContainerFormat,
	DeinterlaceBehaviour,
	HwDecodeBehaviour,
	LanguageListsBehaviour,
	TenBitBehaviour,
	HandbrakeSettings,
	MediaType,
	TranscodePresetCreateRequest,
	TranscodePresetUpdateRequest,
	TranscodePresetView,
	TranscodeTool
} from '$lib/types/api.gen';
import { PRESET_ENCODER_ID } from './encoder-availability';
import { toPayload } from './settings-edit';

export type PresetField = 'name' | 'media_type' | 'tool' | 'preset_ref' | 'container' | 'encoder' | 'extra_args';

/** A null choice is Inherit: the global setting applies. */
export interface DraftBehaviours {
	deinterlace: DeinterlaceBehaviour | null;
	hw_decode: HwDecodeBehaviour | null;
	ten_bit: TenBitBehaviour | null;
	language_lists: LanguageListsBehaviour | null;
}

/** What a draft starts from: a saved preset, or one read from a shared file. */
export type DraftSource = TranscodePresetView | TranscodePresetCreateRequest;

export interface Draft {
	name: string;
	media_type: MediaType;
	tool: TranscodeTool;
	preset_ref: string | null;
	container: ContainerFormat;
	encoder: string;
	extra_args: string;
	settings: HandbrakeSettings;
	/** Encoder family -> HandBrake preset name, as stored; the editor shows it and does not change it.
	 * Null once the base preset moves: ARM then fills the stock bases of the new one. */
	family_bases: Record<string, string> | null;
	behaviours: DraftBehaviours;
	/** Pinned to the encoder of a HandBrake export; set at creation only. */
	imported: boolean;
}

export function settingsOf(s: HandbrakeSettings | null): Required<HandbrakeSettings> {
	return { common: s?.common ?? {}, encoders: s?.encoders ?? {} };
}

export function settingsCount(s: HandbrakeSettings | null): number {
	const n = settingsOf(s);
	return Object.keys(n.common).length + Object.values(n.encoders).reduce((sum, b) => sum + Object.keys(b).length, 0);
}

export function initialDraft(preset: DraftSource | null): Draft {
	return {
		name: preset?.name ?? '',
		media_type: preset?.media_type ?? 'movie',
		tool: preset?.tool ?? 'handbrake',
		preset_ref: preset?.preset_ref ?? null,
		container: preset?.container ?? 'mkv',
		encoder: preset?.encoder ?? PRESET_ENCODER_ID,
		extra_args: preset?.extra_args ?? '',
		settings: settingsOf(preset?.handbrake_settings ?? null),
		family_bases: preset?.family_bases ?? null,
		behaviours: {
			deinterlace: preset?.behaviours?.deinterlace ?? null,
			hw_decode: preset?.behaviours?.hw_decode ?? null,
			ten_bit: preset?.behaviours?.ten_bit ?? null,
			language_lists: preset?.behaviours?.language_lists ?? null
		},
		imported: preset?.imported ?? false
	};
}

// The source's family bases belong to its base preset: they stay while the draft is on that preset and
// drop to null on any other, so the save leaves ARM to fill the stock bases of the new one.
export function sourceBases(d: Draft, source: DraftSource | null): Draft {
	const onSource = source !== null && d.preset_ref === (source.preset_ref ?? null);
	return { ...d, family_bases: onSource ? (source.family_bases ?? null) : null };
}

// vaapi_* catalog ids are the ffmpeg_vaapi engine: HandBrake settings do not apply to them.
export function isVaapiEncoder(encoderId: string): boolean {
	return encoderId.startsWith('vaapi_');
}

export function showTabs(d: Draft): boolean {
	return d.tool === 'handbrake' && !isVaapiEncoder(d.encoder);
}

// The draft holds settings the save will drop because the tabs no longer apply.
export function clearsSettings(d: Draft): boolean {
	return !showTabs(d) && settingsCount(d.settings) > 0;
}

// Settings the tabs cannot show are not sent: the encoder would ignore them.
function settingsPayload(d: Draft): HandbrakeSettings | null {
	return showTabs(d) ? toPayload(d.settings) : null;
}

// Bases belong to HandBrake only; another tool clears them in the same save.
function otherToolClearsBases(d: Draft): { family_bases: null } | Record<string, never> {
	return d.tool === 'handbrake' ? {} : { family_bases: null };
}

function presetFields(d: Draft) {
	return {
		name: d.name,
		tool: d.tool,
		preset_ref: d.preset_ref,
		container: d.container,
		encoder: d.encoder,
		extra_args: d.extra_args || null,
		handbrake_settings: settingsPayload(d),
		behaviours: { ...d.behaviours }
	};
}

export function draftToUpdate(d: Draft): TranscodePresetUpdateRequest {
	return { ...presetFields(d), ...otherToolClearsBases(d) };
}

export function draftToCreate(d: Draft): TranscodePresetCreateRequest {
	return {
		...presetFields(d),
		media_type: d.media_type,
		family_bases: d.tool === 'handbrake' ? d.family_bases : null,
		imported: d.imported
	};
}
