import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import {
	BLADE_RUNNER_HELD,
	BLADE_RUNNER_NO_MATCH,
	TOTAL_RECALL_SHORTLIST,
	report
} from '$lib/__fixtures__/identify-report';
import {
	failedAttemptLines,
	heldMatchLine,
	heldReportOf,
	isCdMusicBrainzMiss,
	isIdentifyMiss,
	isRippedAwaitingIdentity,
	isShortlist,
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

const heldJob = (status: string, extra: Record<string, unknown> = {}) =>
	({
		status,
		title: 'MY_DISC',
		transcode_progress: null,
		metadata_json: { identify_report: BLADE_RUNNER_HELD, flags: { unidentified: true }, ...extra }
	}) as any;

describe('reviewPhaseBadge with a held match', () => {
	it('awaiting_review + held -> CONFIRM TITLE', () => {
		const b = reviewPhaseBadge(heldJob('awaiting_review'));
		expect(b.label).toBe('CONFIRM TITLE');
		expect(b.accent).toBe('var(--color-accent-4)');
	});
	it('awaiting_user_id + held -> CONFIRM TITLE', () => {
		expect(reviewPhaseBadge(heldJob('awaiting_user_id')).label).toBe('CONFIRM TITLE');
	});
	it('ripped_awaiting_identify + held -> CONFIRM TITLE', () => {
		expect(reviewPhaseBadge(heldJob('ripped_awaiting_identify')).label).toBe('CONFIRM TITLE');
	});
	it('unidentified ripped_partial + held -> CONFIRM TITLE', () => {
		expect(reviewPhaseBadge(heldJob('ripped_partial')).label).toBe('CONFIRM TITLE');
	});
	it('previously ripped still wins over a held match', () => {
		const b = reviewPhaseBadge(heldJob('awaiting_review', { previously_ripped: { job_id: 'job_old' } }));
		expect(b.label).toBe('ALREADY RIPPED');
	});
	it('a held match on another status does not change its badge', () => {
		expect(reviewPhaseBadge(heldJob('identified')).label).toBe('READY');
	});
});

describe('heldReportOf', () => {
	it('returns the report while it holds a candidate', () => {
		expect(heldReportOf(heldJob('awaiting_review'))?.held.title).toBe('Blade Runner 2049');
	});
	it('null when nothing is held, no report, null metadata, or no job', () => {
		expect(heldReportOf({ metadata_json: { identify_report: report({ decision: 'accept' }) } })).toBeNull();
		expect(heldReportOf({ metadata_json: {} } as any)).toBeNull();
		expect(heldReportOf({ metadata_json: { identify_report: null } } as any)).toBeNull();
		expect(heldReportOf({ metadata_json: null } as any)).toBeNull();
		expect(heldReportOf(null)).toBeNull();
		expect(heldReportOf(undefined)).toBeNull();
	});
});

describe('heldMatchLine', () => {
	const held = (over: object) => ({ title: 'Iron Man', year: 2008, provider: 'tmdb', ...over }) as never;

	it('names the title, its year and where the match came from', () => {
		expect(heldMatchLine(held({}))).toBe('Iron Man (2008), from TMDb');
	});
	it('leaves the year out when the match has none', () => {
		expect(heldMatchLine(held({ year: null }))).toBe('Iron Man, from TMDb');
	});
	it('is the title alone when no provider is named', () => {
		expect(heldMatchLine(held({ provider: null }))).toBe('Iron Man (2008)');
	});
});

describe('isShortlist', () => {
	it('is a close hold with rows to pick from', () => {
		expect(isShortlist(TOTAL_RECALL_SHORTLIST)).toBe(true);
	});
	it('is not another hold, or a close hold with no rows', () => {
		expect(isShortlist(BLADE_RUNNER_HELD)).toBe(false);
		expect(isShortlist(report({ hold_reasons: ['close'] }))).toBe(false);
		expect(isShortlist(report())).toBe(false);
	});
});

describe('isCdMusicBrainzMiss', () => {
	const cd = (metadata_json: unknown, disc_type = 'cd') => ({ disc_type, metadata_json }) as any;
	it('is a CD flagged unidentified with nothing held', () => {
		expect(isCdMusicBrainzMiss(cd({ flags: { unidentified: true } }))).toBe(true);
		expect(isCdMusicBrainzMiss(cd({ flags: { unidentified: true }, identify_report: report() }))).toBe(true);
	});
	it('is not a CD MusicBrainz found but held for confirmation', () => {
		expect(isCdMusicBrainzMiss(cd({ flags: { unidentified: true }, identify_report: BLADE_RUNNER_HELD }))).toBe(false);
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

// One provider call of the identify report.
const a = (status: string, extra: Record<string, unknown> = {}) => ({
	provider: 'tmdb',
	capability: 'search',
	query: 'MY DISC',
	status,
	count: 0,
	ms: 50,
	...extra
});
// The identify walk's own deadline entry.
const WALK_TIMEOUT = {
	provider: 'identify',
	capability: 'walk',
	query: 'weighted_search',
	status: 'timeout',
	count: 0,
	ms: 25000,
	error: 'identify took longer than 25 s'
};

/** A missed job whose report made these calls (and searched `queries`). */
const missed = (attempts: unknown[], over: Record<string, unknown> = {}, queries: string[] = []) =>
	({
		status: 'awaiting_user_id',
		title: 'MY_DISC',
		metadata_json: { flags: {}, identify_report: report({ attempts: attempts as never, queries }) },
		...over
	}) as any;

describe('missReason', () => {
	it('no report (an older job) gives no line', () => {
		expect(missReason({ status: 'awaiting_user_id', title: 'X', metadata_json: {} } as any)).toBeNull();
		expect(missReason({ status: 'awaiting_user_id', title: 'X', metadata_json: null } as any)).toBeNull();
	});
	it('a job that is not a miss gives no line', () => {
		expect(missReason(missed([a('miss')], { status: 'awaiting_review' }))).toBeNull();
	});
	it('an unidentified job past the review gate still gets the line', () => {
		const job = missed([a('miss')], { status: 'identified' }, ['HEAT']);
		job.metadata_json.flags = { unidentified: true };
		expect(missReason(job)).toContain('"HEAT"');
	});
	it('no provider asked at all: no source is on and set up', () => {
		expect(missReason(missed([]))).toBe('No online source is switched on and set up for this kind of disc.');
		const noAttempts = { status: 'awaiting_user_id', title: 'X', metadata_json: { identify_report: report() } } as any;
		expect(missReason(noAttempts)).toBe('No online source is switched on and set up for this kind of disc.');
	});
	it('a timeout with no miss, from a provider or the walk deadline', () => {
		expect(missReason(missed([a('timeout'), a('error', { provider: 'omdb' })]))).toBe(
			'The lookup timed out. Try the search below.'
		);
		expect(missReason(missed([WALK_TIMEOUT]))).toBe('The lookup timed out. Try the search below.');
	});
	it('otherwise names the first searched title', () => {
		expect(missReason(missed([a('miss'), a('timeout')], {}, ['MY DISC', 'MY DISC 2']))).toBe(
			'No close match for "MY DISC". Try another source in the search below.'
		);
	});
	it('names the closest rejected candidate and why', () => {
		const job = missed([]);
		job.metadata_json.identify_report = BLADE_RUNNER_NO_MATCH;
		expect(missReason(job)).toBe(
			'No close match for "Blade Runner 2049". Closest: Blade Runner 2099 (2026, TV), a movie disc. Try another source in the search below.'
		);
	});
	it('a miss with no rejected candidate names only the searched title', () => {
		const job = missed([]);
		job.metadata_json.identify_report = { ...BLADE_RUNNER_NO_MATCH, candidates: [] };
		expect(missReason(job)).toBe('No close match for "Blade Runner 2049". Try another source in the search below.');
	});
	it('a CD miss has no source-switch hint', () => {
		expect(missReason(missed([a('miss', { provider: 'musicbrainz' })], { disc_type: 'cd' }, ['ALBUM']))).toBe(
			'No source found a close match for "ALBUM".'
		);
	});
	it('falls back to the job title when the report searched nothing', () => {
		expect(missReason(missed([a('miss')]))).toBe(
			'No close match for "MY_DISC". Try another source in the search below.'
		);
	});
});

describe('missing or unknown values', () => {
	it('missReason names this disc when there is no searched title and no job title', () => {
		expect(missReason(missed([a('miss')], { title: null }))).toBe(
			'No close match for "this disc". Try another source in the search below.'
		);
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
	it('names the provider and the error of each timed out or errored call', () => {
		const job = missed([
			a('timeout', { error: 'no answer within 8 s' }),
			a('error', { provider: 'musicbrainz', error: 'status=503' }),
			a('miss', { provider: 'omdb' })
		]);
		expect(failedAttemptLines(job)).toEqual(['TMDb: no answer within 8 s', 'MusicBrainz: status=503']);
	});

	it('falls back to the status, and to the raw id for an unknown provider', () => {
		const job = missed([a('timeout', { provider: 'newprov' }), a('error', { provider: 'omdb', error: '' })]);
		expect(failedAttemptLines(job)).toEqual(['newprov: timeout', 'OMDb: error']);
	});

	it("skips the identify walk's own entries, such as its deadline", () => {
		expect(failedAttemptLines(missed([WALK_TIMEOUT]))).toEqual([]);
	});

	it('drops repeated lines and keeps at most five', () => {
		const same = [a('timeout', { error: 'slow' }), a('timeout', { error: 'slow' })];
		expect(failedAttemptLines(missed(same))).toEqual(['TMDb: slow']);
		const many = Array.from({ length: 8 }, (_, i) => a('error', { error: `r${i}` }));
		expect(failedAttemptLines(missed(many))).toHaveLength(5);
	});

	it('is empty for a job that is not a miss or has no report', () => {
		expect(failedAttemptLines(missed([a('error', { error: 'x' })], { status: 'awaiting_review' }))).toEqual([]);
		expect(failedAttemptLines({ status: 'awaiting_user_id', metadata_json: {} } as any)).toEqual([]);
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
