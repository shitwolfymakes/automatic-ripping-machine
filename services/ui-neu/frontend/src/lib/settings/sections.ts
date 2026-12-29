import type { ConfigFieldMeta, SettingsGroup } from '$lib/types/api.gen';
import type { SettingsData } from '$lib/api/settings';
import { HIDDEN_SECRET } from '$lib/api/config';
import { discKindsOf, foldProviderValues, parseProviderFieldKey } from '$lib/settings/provider-settings';
import { providerLabel } from '$lib/settings/provider-labels';

/** The bespoke layouts a section can take in place of its field list. */
export type SectionLayout = 'identity' | 'gpus' | 'concurrency';

/** Presentation-only grouping for the schema-driven settings tabs, so they
 *  read like the Sessions / Appearance tabs: a tab description, then one
 *  card per section. The backend only knows group + tier; any field this map
 *  doesn't name lands in a trailing card titled after its group. */

interface SettingsSection {
	title: string;
	blurb?: string;
	keys: string[];
	/** Further fields the section claims, after `keys`, in the group's order (fields whose keys are not fixed:
	 *  the providers' own settings). */
	claims?: (field: ConfigFieldMeta) => boolean;
	/** Groups of keys rendered side by side on desktop (each group's own
	 *  keys stack vertically); the whole grid collapses to one column on a
	 *  narrow panel. Keys named here are not repeated in `fields`. */
	columns?: string[][];
	/** Keys rendered last, under a muted "Advanced" divider. Not repeated
	 *  in `fields`. */
	advanced?: string[];
	/** A named layout that renders the whole section from the group's
	 *  fields (its keys are claimed here, so none fall through to the
	 *  trailing card). The section keeps no columns, fields or advanced.
	 *  `identity` is the form's own Identity card; `gpus` and `concurrency`
	 *  are drawn by the form's owner through its `customSection` snippet.
	 *  A custom section with no keys draws no config field and always stays. */
	custom?: SectionLayout;
	/** One help line rendered under the section's fields. */
	note?: string;
	/** Hide each field's own help text in this section (the `note` covers it). */
	hideFieldHelp?: boolean;
	/** Keys this section owns but does not render (a setting with a single
	 *  option, kept at its default until a second option exists). */
	hidden?: string[];
	/** A read-only config flag the section's fields depend on: while the
	 *  form's config has it false, the fields render disabled and `offNote`
	 *  says why (and how to turn it on). */
	onlyWhen?: SectionCondition;
	/** Fields shown only while another field of the form holds one value, by key. */
	showWhen?: Record<string, FieldCondition>;
}

/** A field's condition: `key` holds `is` in the form's values. */
export interface FieldCondition {
	key: string;
	is: string;
}

export interface SectionCondition {
	flag: string;
	offNote: string;
}

/** The section shape `sectionFields()` hands the form: keys already split
 *  into their layout buckets, none repeated across buckets. */
export interface SectionFieldGroups {
	title: string;
	blurb?: string;
	custom?: SectionLayout;
	note?: string;
	hideFieldHelp?: boolean;
	onlyWhen?: SectionCondition;
	showWhen?: Record<string, FieldCondition>;
	columns: ConfigFieldMeta[][];
	fields: ConfigFieldMeta[];
	advanced: ConfigFieldMeta[];
}

const GROUP_BLURBS: Record<string, string> = {
	Identification: 'How ARM works out what a disc is, and where it looks titles up.',
	Keys: 'Keys and the service snapshots ARM uses to identify discs.',
	Ripping: 'What happens when a disc goes in.',
	Transcoding: 'When finished rips are handed to the transcoder.'
};

const SECTIONS: Record<string, SettingsSection[]> = {
	Identification: [
		{
			title: 'Search',
			note: "The service the job page's search box uses for each media type.",
			hideFieldHelp: true,
			keys: ['search_provider_movie', 'search_provider_tv', 'search_provider_music'],
			columns: [['search_provider_movie'], ['search_provider_tv']],
			// Music has one search service (MusicBrainz); nothing to choose yet.
			hidden: ['search_provider_music']
		},
		{
			title: 'Identity',
			blurb: 'How ARM works out what a disc is before it rips, and when it trusts the answer.',
			keys: [
				'movie_sources',
				'episode_sources',
				'music_sources',
				'episode_match_tolerance_seconds',
				'movie_auto_apply',
				'episode_auto_apply',
				'tv_auto_apply',
				'movie_auto_pick_best',
				'tv_auto_pick_best',
				'music_auto_apply',
				'disc_hint_sources'
			],
			// The disc databases' switches (step 2).
			claims: (f) => discKindsOf(f.key) !== undefined,
			custom: 'identity'
		}
	],
	Keys: [
		{ title: 'MakeMKV', keys: ['makemkv_key'] },
		{
			title: 'API keys',
			blurb:
				'Stored on the server. A key that is already set shows as hidden; leave it blank to keep it. Environment variables seed a key once at first boot; after that only what is saved here is used.',
			keys: [],
			claims: (f) => f.tier === 'secret' && parseProviderFieldKey(f.key) !== null
		}
		// Each provider's other settings follow, one section per provider (`providerSections`).
	],
	Ripping: [
		{
			title: 'On insert',
			keys: ['auto_rip_on_insert', 'block_on_miss', 'on_previously_ripped', 'ripping_paused']
		},
		{ title: 'Disc titles', keys: ['min_title_length_seconds'] },
		{
			title: 'Review gate',
			blurb: 'With "Review first", how long ARM waits for you to check the title before it rips anyway.',
			keys: ['hold_for_review', 'manual_wait_seconds']
		},
		{
			title: 'Disc reading',
			blurb: 'How MakeMKV rips a DVD or Blu-ray.',
			keys: ['rip_method', 'rip_auto_full_disc_percent', 'rip_end_on_completion_message'],
			// The threshold only matters to the Auto method.
			showWhen: { rip_auto_full_disc_percent: { key: 'rip_method', is: 'auto' } }
		},
		{
			title: 'Decryption data',
			blurb: 'Key material MakeMKV needs for protected discs, refreshed in the background.',
			keys: ['community_keydb_enabled', 'makemkv_sdf_enabled']
		},
		{ title: 'ISO Ripping', keys: ['max_parallel_iso_rips'] },
		{
			title: 'Raw files',
			blurb: 'The files MakeMKV writes before they are transcoded or moved into your library.',
			keys: ['remove_raw_on_abandon', 'remove_raw_on_delete']
		}
	],
	Transcoding: [
		{ title: 'Transcoding', keys: ['transcode_enabled', 'transcode_capable'], hidden: ['transcode_capable'] },
		{ title: 'Transcode GPUs', keys: [], custom: 'gpus' },
		{
			title: 'Transcode concurrency',
			keys: ['max_parallel_transcodes', 'max_parallel_cpu_transcodes', 'max_parallel_audio_transcodes'],
			custom: 'concurrency'
		},
		{
			title: 'Performance',
			keys: ['max_parallel_stages'],
			onlyWhen: {
				flag: 'stages_copy',
				offNote:
					'Staging is inside raw, so each stage is an instant hard link with nothing to copy. Set a staging folder outside raw to use this.'
			}
		},
		{
			title: 'Automatic changes',
			blurb: 'What the transcoder changes on its own in HandBrake encodes. A transcode profile can override each one.',
			keys: ['transcode_deinterlace', 'transcode_hw_decode', 'transcode_ten_bit', 'transcode_language_lists']
		},
		{
			title: 'Languages',
			blurb: 'Preferred languages, in order, for profiles that set no language list of their own.',
			keys: ['audio_languages', 'subtitle_languages']
		}
	]
};

/** The fields a setup walkthrough step renders: those tagged `setup_step`, in
 *  `setup_order`, plus any field whose widget lives on one of them
 *  (`part_of`), across every settings group. */
export function stepFields(groups: SettingsGroup[], step: string): ConfigFieldMeta[] {
	const all = groups.flatMap((g) => g.fields);
	const tagged = all.filter((f) => f.setup_step === step).sort((a, b) => (a.setup_order ?? 0) - (b.setup_order ?? 0));
	const owners = new Set(tagged.map((f) => f.key));
	const parts = all.filter((f) => f.part_of != null && owners.has(f.part_of));
	return [...tagged, ...parts];
}

/** A synthetic group for SchemaConfigForm holding one setup step's fields. */
export function stepGroup(groups: SettingsGroup[], step: string): SettingsGroup {
	return { name: `setup:${step}`, fields: stepFields(groups, step) };
}

/** The Settings tab (a `#<tab>` hash) that renders a schema group: the config
 *  groups keep their own name, Defaults renders on the Sessions tab, and the
 *  others fold into their lower-case screen tab. */
export function settingsTabFor(groupName: string): string {
	if (groupName === 'Defaults') return 'sessions';
	return ['Identification', 'Keys', 'Ripping'].includes(groupName) ? groupName : groupName.toLowerCase();
}

/** Svelte context key: Settings publishes a getter for the loaded schema groups
 *  so field widgets can deep-link to another tab's field (`#<tab>/<key>`). */
export const SETTINGS_SCHEMA_CONTEXT = Symbol('settings-schema');

/** The Settings deep link for a field: `#<tab>/<key>` on the tab that renders
 *  the field's own schema group, else the field's anchor on the current page
 *  (`#setting-<key>`, e.g. the setup walkthrough, which has no tabs). */
export function settingsFieldHref(key: string, groups: SettingsGroup[] | undefined): string {
	const group = groups?.find((g) => g.fields.some((f) => f.key === key))?.name;
	return group ? `#${settingsTabFor(group)}/${key}` : `#setting-${key}`;
}

/** Retired Settings tab names in old bookmarks and links, mapped to the tab
 *  that replaced them; any other name is returned unchanged. */
export function legacyTab(tab: string): string {
	if (tab === 'Metadata') return 'Identification';
	if (tab === 'appearance') return 'themes';
	return tab;
}

/** A form's saved values folded back into `settings.config`, returned as a
 *  new settings object (the input is not changed). A saved secret is stored
 *  as the masked sentinel the backend returns for a set secret (a cleared
 *  one, sent as null, stays null). */
export function foldSavedConfig(settings: SettingsData, payload: Record<string, unknown>): SettingsData {
	const secret = new Set(
		(settings.schema?.groups ?? []).flatMap((g) => g.fields.filter((f) => f.tier === 'secret').map((f) => f.key))
	);
	const saved = Object.fromEntries(
		Object.entries(payload).map(([k, v]) => [k, secret.has(k) && v != null ? HIDDEN_SECRET : v])
	);
	// A provider setting (`provider_settings.<id>.<field>`) goes into its provider's settings.
	return { ...settings, config: foldProviderValues(settings.config, saved) };
}

/** Display names for config groups whose tab reads differently from the
 *  schema group id (the id stays in `#<group>/<key>` links). */
const GROUP_LABELS: Record<string, string> = { Keys: 'API Keys' };

export function groupLabel(group: string): string {
	return GROUP_LABELS[group] ?? group;
}

export function groupBlurb(group: string): string | undefined {
	return GROUP_BLURBS[group];
}

function present(keys: string[], byKey: Map<string, ConfigFieldMeta>): ConfigFieldMeta[] {
	return keys.map((k) => byKey.get(k)).filter((f): f is ConfigFieldMeta => f !== undefined);
}

/** The fields `section` owns: its listed keys, then the fields it claims that no earlier section placed. */
function sectionOwn(
	section: SettingsSection,
	fields: ConfigFieldMeta[],
	byKey: Map<string, ConfigFieldMeta>,
	placed: Set<string>
): ConfigFieldMeta[] {
	const claims = section.claims;
	const claimed = claims ? fields.filter((f) => claims(f) && !placed.has(f.key)) : [];
	return [...present(section.keys, byKey), ...claimed];
}

/** A declared section's fields, split into its layout buckets. */
function sectionGroup(
	section: SettingsSection,
	own: ConfigFieldMeta[],
	byKey: Map<string, ConfigFieldMeta>
): SectionFieldGroups {
	if (section.custom) {
		return {
			title: section.title,
			blurb: section.blurb,
			custom: section.custom,
			columns: [],
			fields: [],
			advanced: []
		};
	}
	const columns = (section.columns ?? []).map((col) => present(col, byKey)).filter((col) => col.length > 0);
	const advanced = present(section.advanced ?? [], byKey);
	const elsewhere = new Set([...columns.flat(), ...advanced].map((f) => f.key).concat(section.hidden ?? []));
	return {
		title: section.title,
		blurb: section.blurb,
		note: section.note,
		hideFieldHelp: section.hideFieldHelp,
		onlyWhen: section.onlyWhen,
		showWhen: section.showWhen,
		columns,
		fields: own.filter((f) => !elsewhere.has(f.key)),
		advanced
	};
}

/** One section per provider for the provider settings no declared section placed, titled with its label. */
function providerSections(fields: ConfigFieldMeta[]): SectionFieldGroups[] {
	const byProvider = new Map<string, ConfigFieldMeta[]>();
	for (const f of fields) {
		const id = parseProviderFieldKey(f.key)?.provider;
		if (id) byProvider.set(id, [...(byProvider.get(id) ?? []), f]);
	}
	return [...byProvider].map(([id, own]) => ({ title: providerLabel(id), columns: [], fields: own, advanced: [] }));
}

/** Split `fields` into the sections declared for `group`, in declared order,
 *  dropping a section none of whose keys are present (a keyless custom
 *  section always stays), then a section per provider for its remaining
 *  settings, and appending other unmapped fields under the group name. Each
 *  section's own keys are further split into `columns`, `advanced` and the
 *  remaining `fields`, so a key named in `columns` or `advanced` is never
 *  repeated in `fields`. */
export function sectionFields(group: string, allFields: ConfigFieldMeta[]): SectionFieldGroups[] {
	// A `part_of` field is rendered by its owner's widget, never on its own.
	const fields = allFields.filter((f) => f.part_of == null);
	const byKey = new Map(fields.map((f) => [f.key, f]));
	const placed = new Set<string>();
	const out: SectionFieldGroups[] = [];
	for (const section of SECTIONS[group] ?? []) {
		const own = sectionOwn(section, fields, byKey, placed);
		const keyless = section.custom !== undefined && section.keys.length === 0 && !section.claims;
		if (own.length === 0 && !keyless) continue;
		own.forEach((f) => placed.add(f.key));
		out.push(sectionGroup(section, own, byKey));
	}
	const rest = fields.filter((f) => !placed.has(f.key));
	out.push(...providerSections(rest));
	const other = rest.filter((f) => parseProviderFieldKey(f.key) === null);
	if (other.length > 0) out.push({ title: group, columns: [], fields: other, advanced: [] });
	return out;
}

/** Whether the form shows `key`: always, unless its section shows it only while another field holds a value. */
export function fieldShown(
	section: Pick<SectionFieldGroups, 'showWhen'>,
	key: string,
	values: Record<string, unknown>
): boolean {
	const when = section.showWhen?.[key];
	return when === undefined || values[when.key] === when.is;
}
