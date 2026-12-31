// Who set a field of a job or a track: its identity provenance names the source per field.

/** The operator set this field by hand (its provenance is `manual`). */
export function isManual(provenance: Record<string, string> | null | undefined, field: string): boolean {
	return provenance?.[field] === 'manual';
}

// Where a job's season / disc position came from, as a short operator-facing line.
import { DISC_MAP_SOURCE, episodeProvider, shortSourceLabel, sourceLabel } from '$lib/episodes/sources';

const PROVENANCE_LABEL: Record<string, string> = {
	manual: 'set by you',
	'hint:volume_label': 'from the disc label',
	'hint:bd_title': 'from the Blu-ray disc title',
	'hint:iso_name': 'from the file name'
};

const FIELD_LABEL = { season: 'Season', disc_number: 'Disc number', disc_total: 'Disc total' } as const;

/** A claim source's wording ("set by you", "matched by TMDb"): the disc map and an episode placement name their
 * provider, other sources their fixed phrase. */
export function sourceWording(source: string): string | undefined {
	if (source === DISC_MAP_SOURCE) return `from ${sourceLabel(source)}`;
	const provider = episodeProvider(source);
	return provider ? `matched by ${shortSourceLabel(provider)}` : PROVENANCE_LABEL[source];
}

export function provenanceLine(
	field: keyof typeof FIELD_LABEL,
	prov: Record<string, string> | null | undefined
): string | null {
	const source = prov?.[field];
	const label = source ? sourceWording(source) : undefined;
	return label ? `${FIELD_LABEL[field]} ${label}` : null;
}
