// Test mirrors of the identify report the backend stores in `metadata_json.identify_report`, shaped like
// three real discs.
import type { IdentifyReport, ReportCandidate, ReportFeature } from '$lib/types/api.gen';

const THRESHOLDS = { accept: 65, margin: 10, floor: 40, title_min: 0.7 };
const WEIGHTS: Record<string, number> = {
	title_fit: 45,
	year_fit: 15,
	runtime_fit: 20,
	kind_fit: 10,
	provider_agreement: 10
};

/** One feature row with the movie profile's weight for it. */
export function feature(name: string, value: number, note: string): ReportFeature {
	return { name, value, weight: WEIGHTS[name] ?? 0, note };
}

export function candidate(over: Partial<ReportCandidate> & Pick<ReportCandidate, 'title' | 'score'>): ReportCandidate {
	return { year: null, kind: 'movie', provider: 'tmdb', ids: {}, features: [], ...over };
}

/** Blade Runner 2049 (3D): accepted on its title, the file name's year and a 163 vs 164 min runtime. */
export const BLADE_RUNNER_ACCEPTED: IdentifyReport = {
	version: 1,
	decision: 'accept',
	strategy: 'weighted_search',
	profile: 'movie',
	queries: ['Blade Runner 2049'],
	candidates: [
		candidate({
			title: 'Blade Runner 2049',
			year: 2017,
			ids: { tmdb: '335984', imdb: 'tt1856101' },
			poster_url: 'https://image.tmdb.org/br2049.jpg',
			runtime_minutes: 164,
			score: 91.5,
			features: [
				feature('title_fit', 1, "bd_title vs 'Blade Runner 2049': all words"),
				feature('year_fit', 0.9, 'year 2017 from the file name'),
				feature('runtime_fit', 1, 'runtime 164 vs disc 163 min'),
				feature('kind_fit', 0.7, 'single 163-min feature'),
				feature('provider_agreement', 0.6, 'found by TMDb and OMDb')
			]
		})
	],
	shortlist: 0,
	thresholds: THRESHOLDS,
	disc_runtime_minutes: 163,
	attempts: [
		{ provider: 'tmdb', capability: 'search', query: 'Blade Runner 2049', status: 'ok', count: 3, ms: 120 },
		{ provider: 'omdb', capability: 'search', query: 'Blade Runner 2049', status: 'ok', count: 1, ms: 90 }
	],
	hold_reasons: [],
	identified_at: '2026-11-28T10:00:00Z'
};

const TOTAL_RECALL_ROWS: ReportCandidate[] = [
	candidate({
		title: 'Total Recall',
		year: 1990,
		ids: { tmdb: '861', imdb: 'tt0100802' },
		runtime_minutes: 113,
		score: 71,
		features: [
			feature('title_fit', 1, "label vs 'Total Recall': all words"),
			feature('runtime_fit', 1, 'runtime 113 vs disc 113 min')
		]
	}),
	candidate({
		title: 'Total Recall',
		year: 2012,
		ids: { tmdb: '64635' },
		runtime_minutes: 118,
		score: 66.5,
		features: [
			feature('title_fit', 1, "label vs 'Total Recall': all words"),
			feature('runtime_fit', -0.2, 'runtime far off')
		]
	})
];

/** Total Recall: the 1990 film and its 2012 remake both fit a label with no year, so the operator picks. */
export const TOTAL_RECALL_SHORTLIST: IdentifyReport = {
	version: 1,
	decision: 'shortlist',
	strategy: 'weighted_search',
	profile: 'movie',
	queries: ['Total Recall'],
	candidates: TOTAL_RECALL_ROWS,
	shortlist: 2,
	disc_runtime_minutes: 113,
	held: TOTAL_RECALL_ROWS[0],
	hold_reasons: ['close'],
	thresholds: THRESHOLDS,
	attempts: [{ provider: 'tmdb', capability: 'search', query: 'Total Recall', status: 'ok', count: 2, ms: 100 }],
	identified_at: '2026-11-28T10:00:00Z'
};

/** Blade Runner 2049 held for the operator because movie auto-apply is off. */
export const BLADE_RUNNER_HELD: IdentifyReport = {
	...BLADE_RUNNER_ACCEPTED,
	held: BLADE_RUNNER_ACCEPTED.candidates?.[0],
	hold_reasons: ['auto_apply_off']
};

/** A no-match: the only rejected candidate is the 2099 TV show, whose number differs from the disc's 2049. */
export const BLADE_RUNNER_NO_MATCH: IdentifyReport = {
	version: 1,
	decision: 'no_match',
	strategy: 'weighted_search',
	profile: 'movie',
	queries: ['Blade Runner 2049'],
	candidates: [
		candidate({
			title: 'Blade Runner 2099',
			year: 2026,
			kind: 'tv',
			ids: { tmdb: '999' },
			score: 4,
			features: [feature('title_fit', 0.2, 'numbers differ'), feature('kind_fit', -1, 'a movie disc')]
		})
	],
	shortlist: 0,
	thresholds: THRESHOLDS,
	attempts: [{ provider: 'tmdb', capability: 'search', query: 'Blade Runner 2049', status: 'miss', count: 0, ms: 80 }],
	hold_reasons: [],
	identified_at: '2026-11-28T10:00:00Z'
};

/** A report with the given decision and fields, for edge cases the disc fixtures don't cover. */
export function report(over: Partial<IdentifyReport> = {}): IdentifyReport {
	return { version: 1, decision: 'no_match', identified_at: '2026-11-28T10:00:00Z', ...over };
}

/** A report holding one candidate for the operator because auto-apply is off. */
export function heldReport(over: Partial<ReportCandidate> & Pick<ReportCandidate, 'title'>): IdentifyReport {
	const top = candidate({ score: 80, ...over });
	return report({ decision: 'accept', candidates: [top], held: top, hold_reasons: ['auto_apply_off'] });
}
