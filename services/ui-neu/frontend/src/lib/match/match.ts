// Display and merge helpers for the match picker.
import { providerById } from '$lib/stores/metadata-providers.svelte';
import type { IdentityFacts, ProviderRecordView } from '$lib/types/api.gen';
import { plural } from '$lib/utils/plural';

export const RATING_LABEL: Record<string, string> = { imdb: 'IMDb', tmdb: 'TMDb', tvmaze: 'TVmaze' };

export function isSeriesKind(kind: string): boolean {
	return kind === 'tv' || kind === 'series';
}

/** "1974–1975" for a finished run; the start year alone otherwise (a running
 * show and an unknown end look the same). */
export function formatYears(year: number | null | undefined, endYear: number | null | undefined, kind: string): string {
	if (year == null) return '';
	if (isSeriesKind(kind) && endYear != null && endYear !== year) return `${year}-${endYear}`;
	return String(year);
}

export function kindLabel(kind: string): string {
	return isSeriesKind(kind) ? 'TV Series' : 'Movie';
}

/** A film or show search result's facts; null for a result that carries none. */
export function candidateFacts(candidate: ProviderRecordView): IdentityFacts | null {
	return candidate.extension?.kind === 'video' ? (candidate.extension.facts ?? null) : null;
}

/** A candidate's subtitle: its years and kind, then any extra parts,
 * leaving out each part that is empty, joined with " | ". */
export function candidateSubtitle(c: ProviderRecordView, ...extra: string[]): string {
	return [formatYears(c.year, candidateFacts(c)?.end_year, c.kind), kindLabel(c.kind), ...extra]
		.filter(Boolean)
		.join(' | ');
}

export function formatVotes(n: number): string {
	if (n >= 1_000_000) return `${trim(n / 1_000_000)}M votes`;
	if (n >= 1000) return `${trim(n / 1000)}K votes`;
	return `${n} ${plural(n, 'vote')}`;
}

function trim(x: number): string {
	return x >= 10 ? String(Math.round(x)) : x.toFixed(1).replace(/\.0$/, '');
}

/** The provider's own id (under its id key), which GET /api/metadata/details takes; null for a provider the
 * provider list does not have, or one with no ids of its own. */
export function detailsId(c: ProviderRecordView): string | null {
	const idKey = providerById(c.provider)?.id_key;
	return idKey ? (c.external_ids?.[idKey] ?? null) : null;
}

export function candidateKey(c: ProviderRecordView): string {
	const id = detailsId(c);
	return id ? `${c.provider}:${id}` : `${c.provider ?? ''}:${c.title}:${c.year ?? ''}`;
}

function present<T extends object>(o: T | null | undefined): Partial<T> {
	return Object.fromEntries(
		Object.entries(o ?? {}).filter(([, v]) => v != null && !(Array.isArray(v) && v.length === 0))
	) as Partial<T>;
}

/** The merged extension: a film or show's facts merged field by field (detail values win); any other extension is
 * the detail's, else the row's. */
function mergedExtension(row: ProviderRecordView, detail: ProviderRecordView): ProviderRecordView['extension'] {
	if (row.extension?.kind !== 'video' && detail.extension?.kind !== 'video') return detail.extension ?? row.extension;
	const facts = { ...candidateFacts(row), ...present<IdentityFacts>(candidateFacts(detail)) } as IdentityFacts;
	return { kind: 'video', facts };
}

/** A row with its fetched details laid over it: detail values win, row
 * values the detail lacks stay. */
export function mergeCandidate(row: ProviderRecordView, detail: ProviderRecordView): ProviderRecordView {
	return {
		...row,
		...present(detail),
		external_ids: { ...row.external_ids, ...detail.external_ids },
		extension: mergedExtension(row, detail)
	};
}

/** The results heading, "2 results for Kolchak (1974) on TVmaze": the year and the provider only when known. */
export function resultsHeading(
	count: number,
	query: string,
	year: string | number | null | undefined,
	providerLabel: string | null | undefined
): string {
	const when = year ? ` (${year})` : '';
	const on = providerLabel ? ` on ${providerLabel}` : '';
	return `${count} ${plural(count, 'result', 'results')} for ${query}${when}${on}`;
}
