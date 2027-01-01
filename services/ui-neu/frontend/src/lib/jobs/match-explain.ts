// What the identify report (`metadata_json.identify_report`) says about its own decision, in words.
import type { IdentifyReport, JobView, ReportCandidate, ReportFeature } from '$lib/types/api.gen';
import { providerLabel } from '$lib/settings/provider-labels';

type WithMeta = { metadata_json?: JobView['metadata_json'] };

const FEATURE_LABEL: Record<string, string> = {
	title_fit: 'Title',
	year_fit: 'Year',
	runtime_fit: 'Runtime',
	kind_fit: 'Kind',
	provider_agreement: 'Agreement',
	set_fit: 'Disc set'
};

// How each exact-match strategy found the disc, in words.
const STRATEGY_LABEL: Record<string, string> = {
	thediscdb: 'TheDiscDB',
	fingerprint: 'disc fingerprint',
	music_disc_id: 'MusicBrainz disc id',
	music_track_layout: 'track layout'
};

export function identifyReportOf(job: WithMeta | null | undefined): IdentifyReport | null {
	return job?.metadata_json?.identify_report ?? null;
}

/** The candidate that explains the applied title: the row the operator picked, else the winner. A title the
 * operator set by hand without picking a row has none: the report's winner is not what was applied. */
export function explainedCandidate(report: IdentifyReport, setByHand = false): ReportCandidate | null {
	if (report.picked != null) return report.candidates?.[report.picked] ?? null;
	return setByHand ? null : (report.candidates?.[0] ?? null);
}

/** The disc's own runtime in minutes (its feature, or one episode), or null when the disc gave none. */
export function discRuntime(report: IdentifyReport | null): number | null {
	return report?.disc_runtime_minutes ?? null;
}

const minutes = (n: number) => `${Math.round(n)} min`;

/** The notes of the features that count against a candidate, comma separated. */
export function penaltyNotes(c: ReportCandidate): string {
	return (c.features ?? [])
		.filter((f) => f.value < 0)
		.map((f) => f.note)
		.join(', ');
}

/** A candidate's title with its year: `Total Recall (1990)`. */
const titled = (c: ReportCandidate) => (c.year != null ? `${c.title} (${c.year})` : c.title);

export interface ShortlistRow {
	index: number;
	title: string;
	kind: string;
	runtime: string;
	score: string;
	note: string;
}

/** The rows a close shortlist offers (the report's leading `shortlist` candidates), each with what counts against it. */
export function shortlistRows(report: IdentifyReport): ShortlistRow[] {
	return (report.candidates ?? []).slice(0, report.shortlist ?? 0).map((c, index) => ({
		index,
		title: titled(c),
		kind: c.kind === 'tv' ? 'TV' : 'Movie',
		runtime: c.runtime_minutes != null ? minutes(c.runtime_minutes) : 'unknown',
		score: c.score.toFixed(0),
		note: penaltyNotes(c)
	}));
}

export interface MatchPart {
	label: string;
	points: string;
	detail: string;
}

export interface MatchExplanation {
	parts: MatchPart[];
	evidence: string[];
}

function featurePart(f: ReportFeature): MatchPart {
	return { label: FEATURE_LABEL[f.name] ?? f.name, points: (f.value * f.weight).toFixed(1), detail: f.note };
}

function evidenceLines(report: IdentifyReport, c: ReportCandidate): string[] {
	const lines: string[] = [];
	const queries = report.queries ?? [];
	if (report.decision === 'exact' && report.strategy)
		lines.push(`Found by an exact match (${STRATEGY_LABEL[report.strategy] ?? report.strategy}), not by searching`);
	if (queries.length > 0) lines.push(`Searched for ${queries.map((q) => `"${q}"`).join(', ')}`);
	const disc = discRuntime(report);
	if (disc != null) lines.push(`Disc runtime ${minutes(disc)}`);
	if (c.provider) lines.push(`From ${providerLabel(c.provider)}`);
	return lines;
}

/** Why the explained candidate scored as it did, or null when there is none (see explainedCandidate). */
export function matchExplanation(report: IdentifyReport | null, setByHand = false): MatchExplanation | null {
	const c = report ? explainedCandidate(report, setByHand) : null;
	if (!report || !c) return null;
	return { parts: (c.features ?? []).map(featurePart), evidence: evidenceLines(report, c) };
}

/**
 * The closest rejected candidate of a no-match, in words: `Blade Runner 2099 (2026, TV), a movie disc`.
 * Null when the search rejected nothing.
 */
export function closestMiss(report: IdentifyReport | null): string | null {
	const c = report?.decision === 'no_match' ? report.candidates?.[0] : undefined;
	if (!c) return null;
	const tags = [c.year != null ? String(c.year) : null, c.kind === 'tv' ? 'TV' : null].filter(Boolean).join(', ');
	const why = penaltyNotes(c);
	return `${c.title}${tags ? ` (${tags})` : ''}${why ? `, ${why}` : ''}`;
}
