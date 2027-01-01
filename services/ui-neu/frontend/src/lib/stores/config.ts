import { writable } from 'svelte/store';
import { fetchConfig } from '$lib/api/config';
import { fetchMetadataProviders } from '$lib/api/jobs';
import { setMetadataProviders } from '$lib/stores/metadata-providers.svelte';
import { keyedProviders } from '$lib/settings/provider-settings';

// Subsystem AVAILABILITY: whether this deployment can run transcode
// containers at all (a deployment fact, fixed at install time). Existing
// consumers (nav filter, EmptyDashboardPanel, SettingsReviewStep, the
// /transcoder page's own full-page empty state for a ripper-only deep link)
// hide transcoder UI entirely when this is false - neu-style hide, not a
// disabled control.
const _transcoderEnabled = writable<boolean>(true);
// Runtime toggle: capable AND turned on (Settings > Transcoding "Enable
// transcoding"). Encode sessions can only be applied while this is true;
// passthrough sessions work either way. Consumers that want a
// visible-but-disabled presentation read this instead of transcoderEnabled.
const _transcodeRuntimeEnabled = writable<boolean>(true);
// The job page's search provider per media type; nulls until hydrated.
const _searchProviders = writable<{ movie: string | null; tv: string | null }>({ movie: null, tv: null });
// Which keyed search providers have a saved API key. Fails open (a provider it
// does not name counts as keyed) until hydrated or when the config fetch fails:
// the backend still refuses an unkeyed provider with a 400 the search shows.
/** Provider id -> whether its key is saved. */
export type KeyedSources = Record<string, boolean>;
const ALL_KEYED: KeyedSources = {};
const _keyedSources = writable<KeyedSources>(ALL_KEYED);
// Settings > Ripping > Raw files "Remove raw files when a job is deleted" /
// "... abandoned", which the delete and abandon confirmations describe. null
// until hydrated or when the config fetch fails: the dialogs then word the raw
// folder conditionally.
const _removeRawOnDelete = writable<boolean | null>(null);
const _removeRawOnAbandon = writable<boolean | null>(null);

export const transcoderEnabled = { subscribe: _transcoderEnabled.subscribe };
export const transcodeRuntimeEnabled = { subscribe: _transcodeRuntimeEnabled.subscribe };
export const searchProviders = { subscribe: _searchProviders.subscribe };
export const keyedSources = { subscribe: _keyedSources.subscribe };
export const removeRawOnDelete = { subscribe: _removeRawOnDelete.subscribe };
export const removeRawOnAbandon = { subscribe: _removeRawOnAbandon.subscribe };

export function setTranscoderEnabled(value: boolean): void {
	_transcoderEnabled.set(value);
}

export function setTranscodeRuntimeEnabled(value: boolean): void {
	_transcodeRuntimeEnabled.set(value);
}

// null puts a setting back to unknown (as before hydration).
export function setRemoveRawOnDelete(value: boolean | null): void {
	_removeRawOnDelete.set(value);
}

export function setRemoveRawOnAbandon(value: boolean | null): void {
	_removeRawOnAbandon.set(value);
}

export async function hydrateConfig(): Promise<void> {
	try {
		const cfg = await fetchConfig();
		_transcoderEnabled.set(cfg.transcoder_capable);
		_transcodeRuntimeEnabled.set(cfg.transcoder_capable && cfg.transcoder_enabled);
		_searchProviders.set({ movie: cfg.search_provider_movie, tv: cfg.search_provider_tv });
		_keyedSources.set(keyedProviders(cfg.provider_settings));
		_removeRawOnDelete.set(cfg.remove_raw_on_delete);
		_removeRawOnAbandon.set(cfg.remove_raw_on_abandon);
	} catch {
		_transcoderEnabled.set(true);
		_transcodeRuntimeEnabled.set(true);
		_searchProviders.set({ movie: null, tv: null });
		_keyedSources.set(ALL_KEYED);
		_removeRawOnDelete.set(null);
		_removeRawOnAbandon.set(null);
	}
}

// The backend's metadata provider list (stores/metadata-providers). Unlike the
// config above, a failed fetch has no usable default to fail open to (no
// search or episode source could be offered), so it keeps whatever list it had
// and reports false: the root layout asks again on the next navigation.
export async function hydrateMetadataProviders(): Promise<boolean> {
	try {
		setMetadataProviders(await fetchMetadataProviders());
		return true;
	} catch {
		return false;
	}
}
