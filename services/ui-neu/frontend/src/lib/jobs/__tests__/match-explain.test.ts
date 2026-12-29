import { describe, it, expect } from 'vitest';
import {
	closestMiss,
	discRuntime,
	explainedCandidate,
	identifyReportOf,
	matchExplanation,
	penaltyNotes,
	shortlistRows
} from '$lib/jobs/match-explain';
import {
	BLADE_RUNNER_ACCEPTED,
	BLADE_RUNNER_NO_MATCH,
	TOTAL_RECALL_SHORTLIST,
	candidate,
	feature,
	report
} from '$lib/__fixtures__/identify-report';

describe('identifyReportOf', () => {
	it('reads the stored report, or null', () => {
		expect(identifyReportOf({ metadata_json: { identify_report: BLADE_RUNNER_ACCEPTED } })).toBe(BLADE_RUNNER_ACCEPTED);
		expect(identifyReportOf({ metadata_json: {} })).toBeNull();
		expect(identifyReportOf(null)).toBeNull();
	});
});

describe('penaltyNotes', () => {
	it('joins the notes of the features that count against the candidate', () => {
		const c = candidate({
			title: 'X',
			score: 1,
			features: [feature('title_fit', 1, 'all words'), feature('year_fit', -1, 'year differs')]
		});
		expect(penaltyNotes(c)).toBe('year differs');
		expect(penaltyNotes(candidate({ title: 'X', score: 1, features: undefined }))).toBe('');
	});
});

describe('matchExplanation (Blade Runner 2049, accepted)', () => {
	const why = matchExplanation(BLADE_RUNNER_ACCEPTED)!;
	it('lists each feature with its weighted points and its note', () => {
		expect(why.parts.map((p) => [p.label, p.points, p.detail])).toEqual([
			['Title', '45.0', "bd_title vs 'Blade Runner 2049': all words"],
			['Year', '13.5', 'year 2017 from the file name'],
			['Runtime', '20.0', 'runtime 164 vs disc 163 min'],
			['Kind', '7.0', 'single 163-min feature'],
			['Agreement', '6.0', 'found by TMDb and OMDb']
		]);
	});
	it('names the queries and the provider', () => {
		expect(why.evidence).toEqual(['Searched for "Blade Runner 2049"', 'Disc runtime 163 min', 'From TMDb']);
	});
	it.each([
		['thediscdb', 'TheDiscDB'],
		['fingerprint', 'disc fingerprint'],
		['music_disc_id', 'MusicBrainz disc id'],
		['music_track_layout', 'track layout'],
		['new_route', 'new_route']
	])('names the exact route %s in words', (strategy, words) => {
		const exact = { ...BLADE_RUNNER_ACCEPTED, decision: 'exact' as const, strategy, queries: [] };
		expect(matchExplanation(exact)!.evidence[0]).toBe(`Found by an exact match (${words}), not by searching`);
	});
	it('explains nothing for a title set by hand without a picked row, and the picked row when there is one', () => {
		expect(matchExplanation(BLADE_RUNNER_ACCEPTED, true)).toBeNull();
		const picked = matchExplanation({ ...TOTAL_RECALL_SHORTLIST, picked: 1 }, true)!;
		expect(picked.parts[1].detail).toBe('runtime far off');
	});
	it('labels an unknown feature by its name and leaves out a missing provider', () => {
		const r = report({
			decision: 'accept',
			candidates: [candidate({ title: 'X', score: 70, provider: null, features: [feature('set_fit', 1, 'fits')] })]
		});
		r.candidates![0].features!.push({ name: 'new_fit', value: 0.5, weight: 2, note: 'new' });
		const out = matchExplanation(r)!;
		expect(out.parts.map((p) => [p.label, p.points])).toEqual([
			['Disc set', '0.0'],
			['new_fit', '1.0']
		]);
		expect(out.evidence).toEqual([]);
	});
	it('lists no parts for a candidate with no features', () => {
		const r = report({ decision: 'exact', candidates: [candidate({ title: 'X', score: 100, features: undefined })] });
		expect(matchExplanation(r)!.parts).toEqual([]);
	});
	it('is null with no stored candidate', () => {
		expect(matchExplanation({ ...BLADE_RUNNER_ACCEPTED, candidates: [] })).toBeNull();
		expect(matchExplanation(report())).toBeNull();
		expect(matchExplanation(null)).toBeNull();
	});
});

describe('discRuntime', () => {
	it('is the disc runtime the report stored, or null', () => {
		expect(discRuntime(TOTAL_RECALL_SHORTLIST)).toBe(113);
		expect(discRuntime(report())).toBeNull();
		expect(discRuntime(null)).toBeNull();
	});
});

describe('explainedCandidate', () => {
	it('is the picked row when the operator picked one, else the winner', () => {
		expect(explainedCandidate(TOTAL_RECALL_SHORTLIST)?.year).toBe(1990);
		expect(explainedCandidate({ ...TOTAL_RECALL_SHORTLIST, picked: 1 })?.year).toBe(2012);
		expect(explainedCandidate({ ...TOTAL_RECALL_SHORTLIST, picked: 4 })).toBeNull();
		expect(explainedCandidate({ ...TOTAL_RECALL_SHORTLIST, candidates: undefined, picked: 0 })).toBeNull();
		expect(explainedCandidate(TOTAL_RECALL_SHORTLIST, true)).toBeNull();
	});
});

describe('shortlistRows (Total Recall)', () => {
	it('lists the shortlisted candidates by index, with what counts against each', () => {
		expect(shortlistRows(TOTAL_RECALL_SHORTLIST)).toEqual([
			{ index: 0, title: 'Total Recall (1990)', kind: 'Movie', runtime: '113 min', score: '71', note: '' },
			{
				index: 1,
				title: 'Total Recall (2012)',
				kind: 'Movie',
				runtime: '118 min',
				score: '67',
				note: 'runtime far off'
			}
		]);
	});
	it('offers only the leading `shortlist` rows, words a TV row and a row with no year', () => {
		const r = report({
			decision: 'shortlist',
			shortlist: 1,
			candidates: [candidate({ title: 'Show', kind: 'tv', score: 70 }), candidate({ title: 'Other', score: 60 })]
		});
		expect(shortlistRows(r)).toEqual([
			{ index: 0, title: 'Show', kind: 'TV', runtime: 'unknown', score: '70', note: '' }
		]);
	});
	it('is empty for a report with no shortlist or no candidates', () => {
		expect(shortlistRows(report())).toEqual([]);
		expect(shortlistRows(BLADE_RUNNER_ACCEPTED)).toEqual([]);
	});
});

describe('closestMiss', () => {
	it('words the closest rejected candidate with what counts against it', () => {
		expect(closestMiss(BLADE_RUNNER_NO_MATCH)).toBe('Blade Runner 2099 (2026, TV), a movie disc');
	});
	it('drops the tags and the reason when there are none', () => {
		const r = report({ candidates: [candidate({ title: 'Plain', score: 10 })] });
		expect(closestMiss(r)).toBe('Plain');
	});
	it('is null for a hit, an empty no-match, or no report', () => {
		expect(closestMiss(BLADE_RUNNER_ACCEPTED)).toBeNull();
		expect(closestMiss(report())).toBeNull();
		expect(closestMiss(null)).toBeNull();
	});
});
