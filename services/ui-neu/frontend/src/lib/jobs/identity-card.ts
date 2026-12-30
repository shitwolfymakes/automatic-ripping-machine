import type { ConfigFieldMeta } from '$lib/types/api.gen';
import { providerFieldKey } from '$lib/settings/provider-settings';
import { metadataProviders, providersWith } from '$lib/stores/metadata-providers.svelte';

/** Pure helpers behind Settings › Identification › Identity: the Preview panel
 *  rows per disc kind, the two Advanced "Ignore" boxes over
 *  `disc_hint_sources` (set semantics, default order on re-enable), the disc
 *  databases (from the providers' settings) and the tables that drive the
 *  card's other numbered steps (source lists, trust boxes). */

export type DiscKind = 'bluray' | 'dvd' | 'cd';
export type DiscHint = 'bd_title' | 'iso_name' | 'label';

export const DISC_KIND_LABELS: Record<DiscKind, string> = { bluray: 'Blu-ray', dvd: 'DVD', cd: 'CD' };
/** The disc kinds a disc database reads, as its chips name them (a UHD disc is a Blu-ray to the Preview). */
const DATABASE_KIND_LABELS: Record<string, string> = { ...DISC_KIND_LABELS, uhd: 'UHD' };
const HINT_LABELS = { bd_title: 'Disc title metadata', label: 'Volume label' } as const;
const HINT_DEFAULT_ORDER = ['bd_title', 'iso_name', 'label'] as const;

/** The Preview's disc-kind control: the kinds it offers, in order. */
export const DISC_KINDS: readonly DiscKind[] = ['bluray', 'dvd', 'cd'];

interface DiscDatabaseOption {
	key: string;
	label: string;
	chips: string[];
	description: string;
	/** The provider's name, for the Preview's Disc sentence. */
	name: string;
	/** The provider's id, as a ranked list names it. */
	provider: string;
	/** The disc kinds it reads. */
	kinds: string[];
}
interface DiscDatabaseSwitch {
	/** The switch's form key (`provider_settings.<provider>.<field>`). */
	key: string;
	/** The provider's name, for the Preview's Disc sentence. */
	name: string;
	/** The provider's id, as a ranked list names it. */
	provider: string;
	/** The disc kinds it reads. */
	kinds: string[];
}

/** The switches of the disc databases the provider list declares: every provider setting that states the disc
 *  kinds it reads, in provider order. */
function discDatabaseSwitches(): DiscDatabaseSwitch[] {
	return metadataProviders.list.flatMap((p) =>
		p.settings_fields.flatMap((f) =>
			f.disc_kinds ? [{ key: providerFieldKey(p.id, f.name), name: p.label, provider: p.id, kinds: f.disc_kinds }] : []
		)
	);
}

/** Step 2's disc databases: one checkbox row each, for every field of the form that switches a disc database on. */
export function discDatabases(fields: ConfigFieldMeta[]): DiscDatabaseOption[] {
	const switches = discDatabaseSwitches();
	return fields.flatMap((f) => {
		const found = switches.find((sw) => sw.key === f.key);
		if (!found) return [];
		const chips = found.kinds.map((k) => DATABASE_KIND_LABELS[k] ?? k);
		return [{ ...found, label: f.label, chips, description: f.help }];
	});
}

/** The names of the disc databases switched on in `values` that read discs of `kind`, in the form's order. */
function databasesOn(kind: DiscKind, values: Record<string, unknown>, fields: ConfigFieldMeta[]): string[] {
	return discDatabases(fields)
		.filter((db) => values[db.key] && db.kinds.includes(kind))
		.map((db) => db.name);
}

/** The providers of the disc databases switched off in `values` or not reading discs of `kind`: a ranked list's
 *  entry for one of them places nothing on such a disc. */
export function databasesUnused(kind: DiscKind, values: Record<string, unknown>): Set<string> {
	const unused = discDatabaseSwitches().filter((db) => !values[db.key] || !db.kinds.includes(kind));
	return new Set(unused.map((db) => db.provider));
}

/** Step 3's source lists: one ranked list per media kind. */
export const SOURCE_LISTS: { key: string; heading: string }[] = [
	{ key: 'movie_sources', heading: 'Movies' },
	{ key: 'episode_sources', heading: 'TV shows' }
];

/** Step 4's trust boxes: one auto-apply checkbox per media kind (a TV show's match and its episodes apart). */
export const TRUST_OPTIONS: { key: string; label: string }[] = [
	{ key: 'movie_auto_apply', label: 'Apply confident matches | Movies' },
	{ key: 'tv_auto_apply', label: 'Apply confident matches | TV shows' },
	{ key: 'episode_auto_apply', label: 'Apply confident episode matches | TV shows' },
	{ key: 'movie_auto_pick_best', label: 'Pick the best close match | Movies' },
	{ key: 'tv_auto_pick_best', label: 'Pick the best close match | TV shows' },
	{ key: 'music_auto_apply', label: 'Apply confident matches | Music' }
];

/** The providers that map a disc's titles, by label ("A and B"); "the disc map" before the provider list loads. */
function discMaps(): string {
	const labels = providersWith('disc_map').map((p) => p.label);
	return new Intl.ListFormat('en', { type: 'conjunction' }).format(labels) || 'the disc map';
}

/** The Advanced ignore boxes: one per disc hint the card can switch off. */
export const IGNORE_OPTIONS: { hint: DiscHint; label: string; readonly help: string }[] = [
	{
		hint: 'bd_title',
		label: 'Ignore the disc title metadata',
		get help() {
			return `Blu-ray and UHD only. ARM won't use the title stored on the disc and identifies it from the volume label, ${discMaps()} and online lookup instead.`;
		}
	},
	{
		hint: 'iso_name',
		label: 'Ignore the ISO file name',
		get help() {
			return `Only for ISO rips. ARM won't read the title, season, disc number or year from the file name and identifies the disc from its other text, ${discMaps()} and online lookup instead.`;
		}
	},
	{
		hint: 'label',
		label: 'Ignore the volume label',
		get help() {
			return `ARM won't use the volume label and identifies the disc from its title metadata, ${discMaps()} and online lookup instead. A DVD with no title metadata then gets no automatic title search.`;
		}
	}
];

/** Step 3's "No sources on" note: true when the list at `key` is an empty array. */
export function isEmptyList(values: Record<string, unknown>, key: string): boolean {
	return Array.isArray(values[key]) && (values[key] as unknown[]).length === 0;
}

const NO_SOURCES = 'No sources on';

function hintList(values: Record<string, unknown>): string[] {
	const v = values.disc_hint_sources;
	return Array.isArray(v) ? (v as string[]) : [...HINT_DEFAULT_ORDER];
}

export function hintIgnored(values: Record<string, unknown>, hint: DiscHint): boolean {
	return !hintList(values).includes(hint);
}

/** Returns the new disc_hint_sources with `hint` present (ignored=false) or absent, keeping the other entry and the default order. */
export function withHintIgnored(values: Record<string, unknown>, hint: DiscHint, ignored: boolean): string[] {
	const current = hintList(values);
	if (ignored) return current.filter((h) => h !== hint);
	const present = new Set([...current, hint]);
	return HINT_DEFAULT_ORDER.filter((h) => present.has(h));
}

/** The entries switched on in a ranked list, in rank order, less those in `skip`; none for a value that is no list. */
export function enabledSources(
	values: Record<string, unknown>,
	key: string,
	skip: ReadonlySet<string> = new Set()
): string[] {
	const v = values[key];
	return Array.isArray(v) ? (v as string[]).filter((s) => !skip.has(s)) : [];
}

/** The labels (`enum_labels`) of the entries switched on in a ranked list, in rank order, less those in `skip`. */
export function enabledLabels(
	values: Record<string, unknown>,
	key: string,
	fields: ConfigFieldMeta[],
	skip: ReadonlySet<string> = new Set()
): string[] {
	const labels = fields.find((f) => f.key === key)?.enum_labels;
	return enabledSources(values, key, skip).map((s) => labels?.[s] ?? s);
}

interface PreviewSource {
	rank: number;
	label: string;
}
interface PreviewRow {
	key: 'disc' | 'movie' | 'tv' | 'music';
	label: 'Disc' | 'Movies' | 'TV shows' | 'Music';
	sentence?: string;
	sources?: PreviewSource[];
	empty?: string;
	trust?: 'Applies confident matches' | 'Waits for review';
}

const lowerFirst = (s: string) => s.charAt(0).toLowerCase() + s.slice(1);
const sentenceCase = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const joinAnd = (parts: string[]) => parts.join(' and ');

/** The Disc row: the disc's own hints this kind reads, then the disc databases switched on for it. */
function discSentence(kind: DiscKind, values: Record<string, unknown>, fields: ConfigFieldMeta[]): string {
	if (kind === 'cd') {
		const parts = [...(hintIgnored(values, 'label') ? [] : [HINT_LABELS.label]), 'Disc ID (track layout)'];
		return sentenceCase(joinAnd(parts.map(lowerFirst)));
	}
	const kindHints: readonly (keyof typeof HINT_LABELS)[] = kind === 'bluray' ? ['bd_title', 'label'] : ['label'];
	const shown = hintList(values).filter((h): h is keyof typeof HINT_LABELS => (kindHints as string[]).includes(h));
	if (shown.length === 0) return 'Disc text ignored';
	const hints = sentenceCase(joinAnd(shown.map((h) => lowerFirst(HINT_LABELS[h]))));
	const dbs = databasesOn(kind, values, fields);
	return dbs.length ? `${hints}, then ${joinAnd(dbs)}` : hints;
}

function lookupRow(
	kind: DiscKind,
	key: 'movie' | 'tv' | 'music',
	label: 'Movies' | 'TV shows' | 'Music',
	listKey: string,
	trustKey: string,
	values: Record<string, unknown>,
	fields: ConfigFieldMeta[]
): PreviewRow {
	const unused = databasesUnused(kind, values);
	const sources = enabledLabels(values, listKey, fields, unused).map((l, i) => ({ rank: i + 1, label: l }));
	return {
		key,
		label,
		sources,
		...(sources.length ? {} : { empty: NO_SOURCES }),
		trust: values[trustKey] ? 'Applies confident matches' : 'Waits for review'
	};
}

/** The Preview panel's rows for one disc kind, derived live from the form's values. */
export function previewRows(kind: DiscKind, values: Record<string, unknown>, fields: ConfigFieldMeta[]): PreviewRow[] {
	const disc: PreviewRow = { key: 'disc', label: 'Disc', sentence: discSentence(kind, values, fields) };
	if (kind === 'cd')
		return [disc, lookupRow(kind, 'music', 'Music', 'music_sources', 'music_auto_apply', values, fields)];
	return [
		disc,
		lookupRow(kind, 'movie', 'Movies', 'movie_sources', 'movie_auto_apply', values, fields),
		lookupRow(kind, 'tv', 'TV shows', 'episode_sources', 'tv_auto_apply', values, fields)
	];
}
