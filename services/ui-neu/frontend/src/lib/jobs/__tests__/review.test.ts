import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { BLADE_RUNNER_NO_MATCH } from '$lib/__fixtures__/identify-match';
import {
	failedAttemptLines,
	identitySuggestionOf,
	isCdMusicBrainzMiss,
	isIdentifyMiss,
	isRippedAwaitingIdentity,
	missReason,
	reviewPhaseBadge
} from '$lib/jobs/review';

type TP = { state: string; tasks_total: number; tasks_done: number; percent: number } | null;

const badgeJob = (status: string, title: string | null = 'X', transcode_progress: TP = null) =>
	({ status, title, transcode_progress }) as any;

describe('reviewPhaseBadge', () => {
	it('awaiting_review -> REVIEW amber', () => {
		const b = reviewPhaseBadge(badgeJob('awaiting_review'));
		expect(b.label).toBe('REVIEW');
		expect(b.accent).toContain('--color-accent-1');
	});
	it('awaiting_user_id -> IDENTIFY cyan', () => {
		expect(reviewPhaseBadge(badgeJob('awaiting_user_id')).label).toBe('IDENTIFY');
		expect(reviewPhaseBadge(badgeJob('awaiting_user_id')).accent).toContain('--color-accent-4');
	});
	it('ripped_awaiting_identify -> IDENTIFY', () => {
		expect(reviewPhaseBadge(badgeJob('ripped_awaiting_identify')).label).toBe('IDENTIFY');
	});
	it('ripped_partial still flagged unidentified -> IDENTIFY, not NEEDS SESSION', () => {
		const job = { ...badgeJob('ripped_partial'), metadata_json: { flags: { unidentified: true } } };
		expect(reviewPhaseBadge(job).label).toBe('IDENTIFY');
	});
	it('identified -> READY primary', () => {
		const b = reviewPhaseBadge(badgeJob('identified'));
		expect(b.label).toBe('READY');
		expect(b.accent).toContain('--color-primary');
	});
	it('ripped + no title -> RIPPED | NEEDS SESSION (session wins)', () => {
		expect(reviewPhaseBadge(badgeJob('ripped', null)).label).toBe('RIPPED | NEEDS SESSION');
	});
	it('ripped + has title -> RIPPED | NEEDS SESSION', () => {
		expect(reviewPhaseBadge(badgeJob('ripped', 'MysterySuspense')).label).toBe('RIPPED | NEEDS SESSION');
	});
	it('ripped violet accent', () => {
		expect(reviewPhaseBadge(badgeJob('ripped', null)).accent).toContain('--color-accent-3');
	});
	it.each(['ripped', 'ripped_partial'])('%s + a parked session -> RIPPED | SESSION HELD (#864)', (status) => {
		const job = { ...badgeJob(status), parked_applications: [{ id: 'sap_1', session_id: 'ses_a' }] };
		const b = reviewPhaseBadge(job);
		expect(b.label).toBe('RIPPED | SESSION HELD');
		expect(b.accent).toContain('--color-accent-3');
	});
	it('ripped + no parked session -> RIPPED | NEEDS SESSION', () => {
		expect(reviewPhaseBadge({ ...badgeJob('ripped'), parked_applications: [] }).label).toBe('RIPPED | NEEDS SESSION');
	});
});

const SUGGESTION = {
	provider: 'tmdb',
	title: 'Iron Man',
	year: 2008,
	kind: 'movie',
	poster_url: null,
	external_ids: {},
	overview: null,
	payload: {},
	suggested_at: '2026-10-15T10:00:00Z'
};
const heldJob = (status: string, extra: Record<string, unknown> = {}) =>
	({
		status,
		title: 'MY_DISC',
		transcode_progress: null,
		metadata_json: { identity_suggestion: SUGGESTION, flags: { unidentified: true }, ...extra }
	}) as any;

describe('reviewPhaseBadge with an identity suggestion', () => {
	it('awaiting_review + suggestion -> CONFIRM TITLE', () => {
		const b = reviewPhaseBadge(heldJob('awaiting_review'));
		expect(b.label).toBe('CONFIRM TITLE');
		expect(b.accent).toBe('var(--color-accent-4)');
	});
	it('awaiting_user_id + suggestion -> CONFIRM TITLE', () => {
		expect(reviewPhaseBadge(heldJob('awaiting_user_id')).label).toBe('CONFIRM TITLE');
	});
	it('ripped_awaiting_identify + suggestion -> CONFIRM TITLE', () => {
		expect(reviewPhaseBadge(heldJob('ripped_awaiting_identify')).label).toBe('CONFIRM TITLE');
	});
	it('unidentified ripped_partial + suggestion -> CONFIRM TITLE', () => {
		expect(reviewPhaseBadge(heldJob('ripped_partial')).label).toBe('CONFIRM TITLE');
	});
	it('previously ripped still wins over a suggestion', () => {
		const b = reviewPhaseBadge(heldJob('awaiting_review', { previously_ripped: { job_id: 'job_old' } }));
		expect(b.label).toBe('ALREADY RIPPED');
	});
	it('a suggestion on another status does not change its badge', () => {
		expect(reviewPhaseBadge(heldJob('identified')).label).toBe('READY');
	});
});

describe('identitySuggestionOf', () => {
	it('returns the held suggestion', () => {
		expect(identitySuggestionOf(heldJob('awaiting_review'))?.title).toBe('Iron Man');
	});
	it('null when absent, null metadata, or no job', () => {
		expect(identitySuggestionOf({ metadata_json: {} } as any)).toBeNull();
		expect(identitySuggestionOf({ metadata_json: { identity_suggestion: null } } as any)).toBeNull();
		expect(identitySuggestionOf({ metadata_json: null } as any)).toBeNull();
		expect(identitySuggestionOf(null)).toBeNull();
		expect(identitySuggestionOf(undefined)).toBeNull();
	});
});

describe('isCdMusicBrainzMiss', () => {
	const cd = (metadata_json: unknown, disc_type = 'cd') => ({ disc_type, metadata_json }) as any;
	it('is a CD flagged unidentified with no held suggestion', () => {
		expect(isCdMusicBrainzMiss(cd({ flags: { unidentified: true } }))).toBe(true);
		expect(isCdMusicBrainzMiss(cd({ flags: { unidentified: true }, identity_suggestion: null }))).toBe(true);
	});
	it('is not a CD MusicBrainz found but held for confirmation', () => {
		expect(isCdMusicBrainzMiss(cd({ flags: { unidentified: true }, identity_suggestion: SUGGESTION }))).toBe(false);
	});
	it('is not a CD without the flag', () => {
		expect(isCdMusicBrainzMiss(cd({ flags: {} }))).toBe(false);
		expect(isCdMusicBrainzMiss(cd({ flags: { unidentified: false } }))).toBe(false);
		expect(isCdMusicBrainzMiss(cd({}))).toBe(false);
		expect(isCdMusicBrainzMiss(cd(null))).toBe(false);
	});
	it('is not another disc type, or no job', () => {
		expect(isCdMusicBrainzMiss(cd({ flags: { unidentified: true } }, 'dvd'))).toBe(false);
		expect(isCdMusicBrainzMiss(null)).toBe(false);
		expect(isCdMusicBrainzMiss(undefined)).toBe(false);
	});
});

describe('isIdentifyMiss', () => {
	it('is awaiting_user_id, or flagged unidentified', () => {
		expect(isIdentifyMiss({ status: 'awaiting_user_id', metadata_json: null } as any)).toBe(true);
		expect(isIdentifyMiss({ status: 'identified', metadata_json: { flags: { unidentified: true } } } as any)).toBe(
			true
		);
		expect(isIdentifyMiss({ status: 'awaiting_review', metadata_json: { flags: {} } } as any)).toBe(false);
	});
});

describe('isRippedAwaitingIdentity', () => {
	const flagged = (status: string) => ({ status, metadata_json: { flags: { unidentified: true } } }) as any;
	const plain = (status: string) => ({ status, metadata_json: {} }) as any;
	it('is a ripped placeholder, or a ripped job still flagged unidentified', () => {
		expect(isRippedAwaitingIdentity(plain('ripped_awaiting_identify'))).toBe(true);
		expect(isRippedAwaitingIdentity(flagged('ripped_partial'))).toBe(true);
		expect(isRippedAwaitingIdentity(flagged('ripped'))).toBe(true);
	});
	it('is false once identified, and before the rip', () => {
		expect(isRippedAwaitingIdentity(plain('ripped_partial'))).toBe(false);
		expect(isRippedAwaitingIdentity(plain('ripped'))).toBe(false);
		expect(isRippedAwaitingIdentity(flagged('awaiting_user_id'))).toBe(false);
		expect(isRippedAwaitingIdentity(flagged('identified'))).toBe(false);
	});
});

// One stored identify attempt.
const a = (outcome: string, extra: Record<string, unknown> = {}) => ({
	source: 'tmdb',
	step: 'title',
	kind: 'movie',
	outcome,
	detail: null,
	...extra
});

describe('missReason', () => {
	const missed = (attempts: unknown[] | null | undefined, over: Record<string, unknown> = {}) =>
		({
			status: 'awaiting_user_id',
			title: 'MY_DISC',
			metadata_json: { flags: {}, identify_attempts: attempts },
			...over
		}) as any;

	it('no attempts (an older job) gives no line', () => {
		expect(missReason(missed(undefined))).toBeNull();
		expect(missReason(missed(null))).toBeNull();
		expect(missReason(missed([]))).toBeNull();
		expect(missReason({ status: 'awaiting_user_id', title: 'X', metadata_json: null } as any)).toBeNull();
	});
	it('a job that is not a miss gives no line', () => {
		expect(missReason(missed([a('miss')], { status: 'awaiting_review' }))).toBeNull();
	});
	it('an unidentified job past the review gate still gets the line', () => {
		const job = missed([a('miss', { detail: 'HEAT' })], {
			status: 'identified',
			metadata_json: { flags: { unidentified: true }, identify_attempts: [a('miss', { detail: 'HEAT' })] }
		});
		expect(missReason(job)).toContain('"HEAT"');
	});
	it('any no_sources wins', () => {
		expect(missReason(missed([a('miss'), a('no_sources', { source: null, kind: 'tv' })]))).toBe(
			'No online source is switched on for this kind of disc.'
		);
	});
	it('every attempt not_configured', () => {
		expect(missReason(missed([a('not_configured'), a('not_configured', { source: 'omdb' })]))).toBe(
			'No API keys are saved for the sources in your lists.'
		);
	});
	it('a timeout with no miss', () => {
		expect(missReason(missed([a('timeout'), a('error', { source: 'omdb' })]))).toBe(
			'The lookup timed out. Try the search below.'
		);
		expect(
			missReason(
				missed([
					{ source: null, step: 'title', kind: null, outcome: 'timeout', detail: 'lookup took longer than 25 s' }
				])
			)
		).toBe('The lookup timed out. Try the search below.');
	});
	it('otherwise names the last searched title', () => {
		expect(
			missReason(missed([a('miss', { detail: 'MY DISC' }), a('miss', { detail: 'MY DISC 2' }), a('timeout')]))
		).toBe('No close match for "MY DISC 2". Try another source in the search below.');
	});
	it('names the closest rejected candidate and why, from the weighted search', () => {
		const job = missed([a('miss', { detail: 'blade runner 2049 3d' })]);
		job.metadata_json.identify_match = BLADE_RUNNER_NO_MATCH;
		expect(missReason(job)).toBe(
			'No close match for "Blade Runner 2049". Closest: Blade Runner 2099 (2026, TV), numbers differ. Try another source in the search below.'
		);
	});
	it('a weighted miss with no rejected candidate names only the searched title', () => {
		const job = missed([a('miss')]);
		job.metadata_json.identify_match = { ...BLADE_RUNNER_NO_MATCH, candidates: [] };
		expect(missReason(job)).toBe('No close match for "Blade Runner 2049". Try another source in the search below.');
	});
	it('a CD miss has no source-switch hint', () => {
		expect(missReason(missed([a('miss', { detail: 'ALBUM' })], { disc_type: 'cd' }))).toBe(
			'No source found a close match for "ALBUM".'
		);
	});
	it('falls back to the job title when no title attempt carries one', () => {
		expect(missReason(missed([a('miss', { step: 'imdb', detail: 'tt1' })]))).toBe(
			'No close match for "MY_DISC". Try another source in the search below.'
		);
	});
	it('the whole-dispatch timeout entry is not a searched title', () => {
		const attempts = [
			a('miss', { detail: 'HEAT' }),
			{ source: null, step: 'title', kind: null, outcome: 'timeout', detail: 'lookup took longer than 25 s' }
		];
		expect(missReason(missed(attempts))).toBe('No close match for "HEAT". Try another source in the search below.');
	});
});

describe('missing or unknown values', () => {
	it('missReason names this disc when there is no searched title and no job title', () => {
		const attempts = [{ source: 'tmdb', step: 'title', outcome: 'miss', detail: null }];
		const noTitle = { status: 'awaiting_user_id', title: null, metadata_json: { identify_attempts: attempts } } as any;
		expect(missReason(noTitle)).toBe('No close match for "this disc". Try another source in the search below.');
	});
	it('reviewPhaseBadge of a job without a status has an empty label', () => {
		expect(reviewPhaseBadge({ status: undefined, title: null, transcode_progress: null } as any)).toEqual({
			label: '',
			accent: 'var(--color-primary)',
			ink: 'var(--color-on-primary)'
		});
	});
});

describe('failedAttemptLines', () => {
	const missed = (attempts: unknown[] | null | undefined, over: Record<string, unknown> = {}) =>
		({
			status: 'awaiting_user_id',
			metadata_json: { flags: {}, identify_attempts: attempts },
			...over
		}) as any;

	it('names the provider and the reason of each timed out or errored attempt', () => {
		const job = missed([
			a('timeout', { reason: 'no answer within 8 s' }),
			a('error', { source: 'musicbrainz', reason: 'status=503' }),
			a('miss', { source: 'omdb' })
		]);
		expect(failedAttemptLines(job)).toEqual(['TMDb: no answer within 8 s', 'MusicBrainz: status=503']);
	});

	it('prefers the reason over the detail', () => {
		const job = missed([a('error', { reason: 'status=503', detail: 'tt0133093' })]);
		expect(failedAttemptLines(job)).toEqual(['TMDb: status=503']);
	});

	it('falls back to the detail, then the outcome, and to the raw id for an unknown provider', () => {
		const job = missed([
			a('error', { detail: 'tt0133093' }),
			a('timeout', { source: 'newprov' }),
			a('error', { source: 'omdb', reason: '' })
		]);
		expect(failedAttemptLines(job)).toEqual(['TMDb: tt0133093', 'newprov: timeout', 'OMDb: error']);
	});

	it('skips attempts without a source, such as the whole-dispatch timeout', () => {
		expect(failedAttemptLines(missed([a('timeout', { source: null, detail: 'took longer than 30 s' })]))).toEqual([]);
	});

	it('drops repeated lines and keeps at most five', () => {
		const same = [a('timeout', { reason: 'slow' }), a('timeout', { reason: 'slow' })];
		expect(failedAttemptLines(missed(same))).toEqual(['TMDb: slow']);
		const many = Array.from({ length: 8 }, (_, i) => a('error', { reason: `r${i}` }));
		expect(failedAttemptLines(missed(many))).toHaveLength(5);
	});

	it('is empty for a job that is not a miss or has no attempts', () => {
		expect(failedAttemptLines(missed([a('error', { reason: 'x' })], { status: 'awaiting_review' }))).toEqual([]);
		expect(failedAttemptLines(missed(undefined))).toEqual([]);
		expect(failedAttemptLines({ status: 'awaiting_user_id', metadata_json: null } as any)).toEqual([]);
	});
});

describe('reviewPhaseBadge contrast', () => {
	const tokens = readFileSync(resolve(__dirname, '../../styles/tokens.css'), 'utf8');
	const decl = (name: string) => new RegExp(`${name}:\\s*([^;]+);`).exec(tokens)?.[1].trim() as string;
	const rgb = (name: string): [number, number, number] => {
		const v = decl(name);
		const ref = /^var\((--[\w-]+)\)$/.exec(v);
		if (ref) return rgb(ref[1]);
		const m = /^rgb\((\d+),\s*(\d+),\s*(\d+)\)$/.exec(v) as RegExpExecArray;
		return [Number(m[1]), Number(m[2]), Number(m[3])];
	};
	const lum = (c: number[]) => {
		const [r, g, b] = c.map((v) => {
			const x = v / 255;
			return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4;
		});
		return 0.2126 * r + 0.7152 * g + 0.0722 * b;
	};
	const ratio = (a: number[], b: number[]) => {
		const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
		return (hi + 0.05) / (lo + 0.05);
	};
	const token = (cssVar: string) => /^var\((--[\w-]+)\)$/.exec(cssVar)?.[1] as string;

	const jobs = ['awaiting_review', 'awaiting_user_id', 'identified', 'ripped', 'transcoding'].map((st) => badgeJob(st));
	jobs.push(heldJob('awaiting_review'));

	it.each(jobs.map((j) => [j.status as string, j]))('%s: ink on fill is at least 4.5:1', (_s, job) => {
		const b = reviewPhaseBadge(job);
		// Fills and inks are fixed in :root and unchanged under .dark, so one pair covers both themes.
		expect(ratio(rgb(token(b.ink)), rgb(token(b.accent)))).toBeGreaterThanOrEqual(4.5);
	});
});
