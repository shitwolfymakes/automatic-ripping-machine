import { describe, it, expect } from 'vitest';
import type { JobView } from '$lib/types/api.gen';
import {
	appliedSessionName,
	cancelWording,
	cancelConfirmMessage,
	reviewBanner,
	reviewStatus,
	discFactsLine,
	episodeMatchingDetail,
	matchDetailLine,
	matchProviderLabel,
	reviewCountdown,
	reviewFlags,
	reviewSourceRow,
	startBlockedReason,
	suggestionBanner,
	titlesFailedNote,
	type StatusLabelFlags
} from '../review-card';
import { createDriveSummary, createIsoDrive } from '$lib/__fixtures__/drive';
import { createJob } from '$lib/__fixtures__/job';

const none: StatusLabelFlags = {
	previouslyRipped: false,
	suggestion: false,
	reviewGate: false,
	postRip: false,
	rippedNeedsIdentity: false,
	counting: false
};

describe('reviewFlags', () => {
	const gate = { isReviewGate: true, isPostRip: false, rippedNeedsIdentity: false };

	it('reads the gate and the held report from the job, and carries the hold, the title read and the countdown', () => {
		const plain = createJob();
		expect(reviewFlags(plain, gate, { previouslyRipped: false, titles: 'pending', counting: false })).toEqual({
			previouslyRipped: false,
			suggestion: false,
			reviewGate: true,
			postRip: false,
			rippedNeedsIdentity: false,
			titles: 'pending',
			counting: false
		});
		const held = createJob({ metadata_json: { identify_report: { held: true } } } as unknown as Partial<JobView>);
		expect(reviewFlags(held, gate, { previouslyRipped: true, titles: undefined, counting: true })).toMatchObject({
			previouslyRipped: true,
			suggestion: true,
			counting: true
		});
	});
});

describe('reviewStatus', () => {
	it('says Awaiting Review when no flag is set', () => {
		expect(reviewStatus(none)).toEqual({ label: 'Awaiting Review', icon: 'clock' });
	});
	it('says Ripped when only postRip is set', () => {
		expect(reviewStatus({ ...none, postRip: true })).toEqual({ label: 'Ripped: Apply Session', icon: 'check-circle' });
	});
	it('says Ready when only reviewGate is set, counting or not', () => {
		const ready = { label: 'Ready: Review & Start', icon: 'play-circle' };
		expect(reviewStatus({ ...none, reviewGate: true })).toEqual(ready);
		expect(reviewStatus({ ...none, reviewGate: true, counting: true })).toEqual(ready);
	});
	it('says Confirm the title when only suggestion is set', () => {
		expect(reviewStatus({ ...none, suggestion: true })).toEqual({
			label: 'Confirm the title: use it or search',
			icon: 'question-circle'
		});
	});
	it('lets previouslyRipped win over every other flag', () => {
		expect(
			reviewStatus({
				...none,
				previouslyRipped: true,
				suggestion: true,
				reviewGate: true,
				postRip: true,
				rippedNeedsIdentity: true
			})
		).toEqual({ label: 'Already ripped: Rip again or Abandon', icon: 'refresh' });
	});
	it('lets suggestion win over reviewGate, postRip and rippedNeedsIdentity', () => {
		const confirm = { label: 'Confirm the title: use it or search', icon: 'question-circle' };
		expect(reviewStatus({ ...none, suggestion: true, reviewGate: true, postRip: true })).toEqual(confirm);
		expect(reviewStatus({ ...none, suggestion: true, rippedNeedsIdentity: true })).toEqual(confirm);
	});
	it('lets reviewGate win over postRip', () => {
		expect(reviewStatus({ ...none, reviewGate: true, postRip: true })).toEqual({
			label: 'Ready: Review & Start',
			icon: 'play-circle'
		});
	});
	it('says Needs Identity when only rippedNeedsIdentity is set', () => {
		expect(reviewStatus({ ...none, rippedNeedsIdentity: true })).toEqual({
			label: 'Ripped: Needs Identity',
			icon: 'tag'
		});
	});
	it('says MakeMKV is reading the titles, ahead of Ready', () => {
		expect(reviewStatus({ ...none, reviewGate: true, titles: 'pending' })).toEqual({
			label: 'Reading titles with MakeMKV...',
			icon: 'loader'
		});
	});
	it('says MakeMKV could not read the disc, ahead of everything but a previous rip', () => {
		expect(reviewStatus({ ...none, suggestion: true, reviewGate: true, titles: 'failed' })).toEqual({
			label: 'MakeMKV cannot read this disc',
			icon: 'stop-octagon'
		});
		expect(reviewStatus({ ...none, previouslyRipped: true, titles: 'failed' }).icon).toBe('refresh');
	});
});

describe('reviewBanner', () => {
	const bare = (spec: object) => ({ filled: false, detail: null, actions: [], countdown: false, ...spec });

	it.each<[string, StatusLabelFlags, object]>([
		[
			'a previously ripped disc asks the operator to rip again or abandon, in the warning tone',
			{ ...none, previouslyRipped: true },
			{
				tone: 'warning',
				icon: 'pause-circle',
				filled: true,
				headline: 'Already ripped. Rip it again, or abandon?',
				actions: ['start', 'abandon']
			}
		],
		[
			'a failed title read is the danger tone with the recovery buttons and Abandon',
			{ ...none, reviewGate: true, titles: 'failed' },
			{
				tone: 'danger',
				icon: 'stop-octagon',
				headline: 'MakeMKV cannot read this disc',
				detail: 'Clean the disc and re-identify, or abandon the job.',
				actions: ['start', 'abandon']
			}
		],
		[
			'a held match offers Use this title and Search; the caller writes the match line',
			{ ...none, suggestion: true },
			{
				tone: 'info',
				icon: 'search',
				headline: 'ARM found a match. Use it, or search?',
				actions: ['use-match', 'search']
			}
		],
		[
			'a running title read is a bare status',
			{ ...none, reviewGate: true, titles: 'pending' },
			{ tone: 'info', icon: 'loader', headline: 'Reading titles with MakeMKV' }
		],
		[
			'the review gate is Ready with Start rip, the countdown on the headline while it runs',
			{ ...none, reviewGate: true, counting: true },
			{
				tone: 'info',
				icon: 'play-circle',
				headline: 'Ready. Ripping starts in',
				detail: 'Review the titles now, or let it start on its own.',
				actions: ['start'],
				countdown: true
			}
		],
		[
			'the review gate with no countdown running is Ready',
			{ ...none, reviewGate: true },
			{
				tone: 'info',
				icon: 'play-circle',
				headline: 'Ready',
				detail: 'Review the titles now, or let it start on its own.',
				actions: ['start'],
				countdown: true
			}
		],
		[
			'a ripped disc asks for its session',
			{ ...none, postRip: true },
			{
				tone: 'info',
				icon: 'check-circle',
				headline: 'Ripped. Choose a session to transcode with',
				actions: ['apply-session']
			}
		],
		[
			'a ripped disc with no identity asks for a search, in the warning tone',
			{ ...none, rippedNeedsIdentity: true },
			{
				tone: 'warning',
				icon: 'question-circle',
				headline: 'Ripped, but not identified',
				detail: 'Search for the title so the files can be named and filed.',
				actions: ['search']
			}
		],
		['no flag is Awaiting review', none, { tone: 'info', icon: 'clock', headline: 'Awaiting review' }]
	])('%s', (_name, flags, spec) => {
		expect(reviewBanner(flags)).toEqual(bare(spec));
	});

	it('takes the first flag in order: the hold, the failed read, the match, the pending read, the gate, the rip', () => {
		const all: StatusLabelFlags = {
			previouslyRipped: true,
			suggestion: true,
			reviewGate: true,
			postRip: true,
			rippedNeedsIdentity: true,
			titles: 'failed',
			counting: true
		};
		expect(reviewBanner(all).icon).toBe('pause-circle');
		expect(reviewBanner({ ...all, previouslyRipped: false }).icon).toBe('stop-octagon');
		expect(reviewBanner({ ...all, previouslyRipped: false, titles: 'pending' }).icon).toBe('search');
		expect(reviewBanner({ ...all, previouslyRipped: false, titles: 'pending', suggestion: false }).icon).toBe('loader');
		expect(reviewBanner({ ...all, previouslyRipped: false, titles: undefined, suggestion: false }).icon).toBe(
			'play-circle'
		);
		expect(
			reviewBanner({ ...all, previouslyRipped: false, titles: undefined, suggestion: false, reviewGate: false }).icon
		).toBe('check-circle');
		expect(reviewBanner({ ...none, postRip: true, rippedNeedsIdentity: true }).icon).toBe('check-circle');
	});
});

describe('suggestionBanner', () => {
	it('is the held match banner, or the shortlist that keeps its table and offers Search alone', () => {
		expect(suggestionBanner(false)).toEqual(reviewBanner({ ...none, suggestion: true }));
		expect(suggestionBanner(true)).toEqual({
			tone: 'info',
			icon: 'search',
			filled: false,
			headline: 'Several titles fit this disc',
			detail: null,
			actions: ['search'],
			countdown: false
		});
	});
});
describe('startBlockedReason', () => {
	it('is null when the titles are in, or the state is unknown', () => {
		expect(startBlockedReason('ready')).toBeNull();
		expect(startBlockedReason(undefined)).toBeNull();
	});
	it('says why Start waits', () => {
		expect(startBlockedReason('pending')).toBe('Waiting for MakeMKV to read the disc');
		expect(startBlockedReason('failed')).toBe('MakeMKV could not read this disc');
	});
});

describe('episodeMatchingDetail', () => {
	it('gives the source and both counts', () => {
		expect(episodeMatchingDetail({ source: 'TMDb', total: 6, unmatched: 2 })).toBe('TMDb, 4 of 6 titles');
	});
	it('gives the counts alone when no source is known', () => {
		expect(episodeMatchingDetail({ source: null, total: 6, unmatched: 2 })).toBe('4 of 6 titles');
	});
	it('gives the source alone when unmatched is null', () => {
		expect(episodeMatchingDetail({ source: 'TMDb', total: 6, unmatched: null })).toBe('TMDb');
	});
	it('leaves the counts out when total is 0', () => {
		expect(episodeMatchingDetail({ source: 'TMDb', total: 0, unmatched: 0 })).toBe('TMDb');
	});
	it('leaves the counts out when total is null', () => {
		expect(episodeMatchingDetail({ source: 'TMDb', total: null, unmatched: 2 })).toBe('TMDb');
	});
	it('gives null when nothing is known', () => {
		expect(episodeMatchingDetail({ source: null, total: null, unmatched: null })).toBeNull();
	});
});

describe('matchDetailLine', () => {
	const withEnd = (year: number | null, end?: number | null) =>
		({ year, metadata_json: { identity: { facts: { end_year: end } } } }) as Pick<JobView, 'year' | 'metadata_json'>;

	it('gives the span for a TV series whose end year differs', () => {
		expect(matchDetailLine(withEnd(1974, 1975), true, undefined)).toBe('TV Series, 1974-1975');
	});
	it('gives one year when the end year equals the year', () => {
		expect(matchDetailLine(withEnd(1974, 1974), true, undefined)).toBe('TV Series, 1974');
	});
	it('gives one year when the end year is unset', () => {
		expect(matchDetailLine(withEnd(1974, null), true, undefined)).toBe('TV Series, 1974');
	});
	it('gives only the kind for TV with no year', () => {
		expect(matchDetailLine(withEnd(null), true, undefined)).toBe('TV Series');
	});
	it('leaves the years out when only an end year is set', () => {
		expect(matchDetailLine(withEnd(null, 1975), true, undefined)).toBe('TV Series');
	});
	it('gives the video type label and the year off TV', () => {
		expect(matchDetailLine(withEnd(1999), false, 'movie')).toBe('Movie, 1999');
	});
	it('gives an empty string with no video type and no year', () => {
		expect(matchDetailLine(withEnd(null), false, undefined)).toBe('');
	});
	it('gives only the year off TV when there is no video type', () => {
		expect(matchDetailLine(withEnd(1999), false, undefined)).toBe('1999');
	});
	it('copes with no metadata_json at all', () => {
		const job = { year: 2001 } as Pick<JobView, 'year' | 'metadata_json'>;
		expect(matchDetailLine(job, false, 'movie')).toBe('Movie, 2001');
	});
});

describe('matchProviderLabel', () => {
	const withIdentity = (identity: unknown) => ({ metadata_json: { identity } }) as Pick<JobView, 'metadata_json'>;

	it('gives null with no metadata_json', () => {
		expect(matchProviderLabel({} as Pick<JobView, 'metadata_json'>)).toBeNull();
	});
	it('gives null with no identity', () => {
		expect(matchProviderLabel({ metadata_json: {} })).toBeNull();
	});
	it('gives null with no provider', () => {
		expect(matchProviderLabel(withIdentity({}))).toBeNull();
	});
	it('gives null for a manual match', () => {
		expect(matchProviderLabel(withIdentity({ provider: 'manual' }))).toBeNull();
	});
	it('gives the label for a known provider', () => {
		expect(matchProviderLabel(withIdentity({ provider: 'tmdb' }))).toBe('TMDb');
	});
	it('shows an unknown provider as itself', () => {
		expect(matchProviderLabel(withIdentity({ provider: 'acme' }))).toBe('acme');
	});
});

describe('discFactsLine', () => {
	const disc = { disc_type: 'bluray', disc_number: null, disc_total: null } as const;
	it('joins the type, the disc number with its total and the title count', () => {
		expect(discFactsLine({ ...disc, disc_number: 1, disc_total: 4 }, 6)).toBe('Blu-ray, Disc 1/4, 6 titles');
	});
	it('shows a disc number with no total as "Disc n"', () => {
		expect(discFactsLine({ ...disc, disc_number: 2 }, 6)).toBe('Blu-ray, Disc 2, 6 titles');
	});
	it('leaves out the disc number when there is none', () => {
		expect(discFactsLine({ ...disc, disc_total: 4 }, 6)).toBe('Blu-ray, 6 titles');
	});
	it('leaves out the titles part for a count of 0', () => {
		expect(discFactsLine({ ...disc, disc_number: 1, disc_total: 4 }, 0)).toBe('Blu-ray, Disc 1/4');
	});
	it('leaves out the titles part when the count is undefined', () => {
		expect(discFactsLine(disc, undefined)).toBe('Blu-ray');
	});
	it('says Unknown with no disc type', () => {
		expect(discFactsLine({ ...disc, disc_type: undefined } as unknown as typeof disc, undefined)).toBe('Unknown');
	});
});

describe('reviewSourceRow', () => {
	const job = { drive_id: 'drv_1' };
	it('names the drive when there is no ISO', () => {
		expect(reviewSourceRow(job, createDriveSummary({ name: 'Drive A' }))).toEqual({ label: 'Drive', value: 'Drive A' });
	});
	it('gives an empty value with no drive and no drive id', () => {
		expect(reviewSourceRow({ drive_id: null }, null)).toEqual({ label: 'Drive', value: '' });
	});
	it('falls back to the raw drive id when the drive is unknown', () => {
		expect(reviewSourceRow(job, null)).toEqual({ label: 'Drive', value: 'drv_1' });
		expect(reviewSourceRow(job, undefined)).toEqual({ label: 'Drive', value: 'drv_1' });
	});
	it('labels an ISO source of kind iso as ISO', () => {
		expect(reviewSourceRow(job, createIsoDrive('a.iso'))).toEqual({ label: 'ISO', value: 'a.iso' });
	});
	it('labels an ISO source of kind folder as Folder', () => {
		expect(reviewSourceRow(job, createIsoDrive('movie', 'folder'))).toEqual({ label: 'Folder', value: 'movie' });
	});
	it('names a retired virtual drive under Drive', () => {
		expect(reviewSourceRow(job, createIsoDrive('a.iso', 'iso', { retired: true }))).toEqual({
			label: 'Drive',
			value: 'a.iso'
		});
	});
});

describe('appliedSessionName', () => {
	const names = new Map([['ses_a', 'Plex 1080p']]);
	it('prefers the parked line over a pending id', () => {
		expect(appliedSessionName('Plex 1080p, waiting', 'ses_a', names)).toBe('Plex 1080p, waiting');
	});
	it('gives null with no parked line and no pending id', () => {
		expect(appliedSessionName(null, undefined, names)).toBeNull();
	});
	it('gives the name of a known pending session', () => {
		expect(appliedSessionName(null, 'ses_a', names)).toBe('Plex 1080p');
	});
	it('shows an unknown short pending id as itself', () => {
		expect(appliedSessionName(null, 'ses_b', names)).toBe('ses_b');
	});
	it('shortens an unknown pending id longer than 15 characters', () => {
		expect(appliedSessionName(null, 'ses_0123456789abcdef', names)).toBe('ses_0123456789a...');
	});
});

describe('titlesFailedNote', () => {
	it('adds nothing after the no_disc and drive_busy sentences, which name retry and eject', () => {
		expect(titlesFailedNote('no_disc', true)).toBeNull();
		expect(titlesFailedNote('drive_busy', false)).toBeNull();
	});

	it('names retry, the whole-disc copies and eject at the review gate', () => {
		expect(titlesFailedNote('timed_out', true)).toBe(
			'Retry the title read, rip the whole disc as a data disc or an ISO dump, or eject to end this job. ' +
				'A whole-disc copy takes what the drive returns, so it may still be encrypted.'
		);
	});

	it('names retry and eject without the whole-disc copies', () => {
		expect(titlesFailedNote(undefined, false)).toBe('Retry the title read, or eject to end this job.');
	});

	it('leaves retry out for an expired MakeMKV, whose sentence says to update the image', () => {
		expect(titlesFailedNote('makemkv_expired', false)).toBe('Until then, eject to end this job.');
		expect(titlesFailedNote('makemkv_expired', true)).toBe(
			'Until then, rip the whole disc as a data disc or an ISO dump, or eject to end this job. ' +
				'A whole-disc copy takes what the drive returns, so it may still be encrypted.'
		);
	});
});

describe('cancelWording', () => {
	const flags = { ejects: false, previouslyRipped: false, fromIso: false };

	it('ejects a disc MakeMKV could not read', () => {
		expect(cancelWording({ ...flags, ejects: true, previouslyRipped: true })).toEqual({
			button: 'Eject',
			buttonTitle: 'Eject the disc and end this job',
			title: 'Eject disc',
			question: 'Eject the disc and end this job?',
			confirmLabel: 'Eject'
		});
	});

	it('cancels a job', () => {
		expect(cancelWording(flags)).toEqual({
			button: 'Cancel',
			buttonTitle: undefined,
			title: 'Cancel job',
			question: 'Cancel this job?',
			confirmLabel: 'Cancel job'
		});
	});

	it('abandons a held repeat disc, the one word the banner and the heading share', () => {
		expect(cancelWording({ ...flags, previouslyRipped: true })).toEqual({
			button: 'Abandon',
			buttonTitle: undefined,
			title: 'Abandon job',
			question: 'Abandon this job?',
			confirmLabel: 'Abandon'
		});
	});

	it('names the virtual drive of an ISO rip', () => {
		expect(cancelWording({ ...flags, fromIso: true, previouslyRipped: true })).toEqual({
			button: 'Abandon',
			buttonTitle: 'Cancel the rip and remove the virtual drive',
			title: 'Abandon job',
			question: 'Cancel this rip and remove the virtual drive?',
			confirmLabel: 'Abandon'
		});
	});

	it('keeps the virtual-drive title when an ISO rip ejects', () => {
		expect(cancelWording({ ...flags, ejects: true, fromIso: true })).toMatchObject({
			button: 'Eject',
			buttonTitle: 'Cancel the rip and remove the virtual drive'
		});
	});
});

describe('reviewCountdown', () => {
	it('runs while nothing pauses or holds it', () => {
		expect(reviewCountdown(createJob({ status: 'awaiting_review' }), false)).toEqual({ held: null, paused: false });
	});

	it('freezes under a pause', () => {
		expect(reviewCountdown(createJob(), true)).toEqual({ held: null, paused: true });
	});

	it('is held, and frozen, while a TV video disc has its episodes guessed', () => {
		expect(reviewCountdown(createJob({ media_type: 'tv', episodes_unsure: true }), false)).toEqual({
			held: 'Held: episodes are a guess',
			paused: true
		});
	});

	it.each(['cd', 'data'] as const)('is not held on a %s disc', (disc_type) => {
		expect(reviewCountdown(createJob({ disc_type, media_type: 'tv', episodes_unsure: true }), false).held).toBeNull();
	});

	it('is not held on a movie', () => {
		expect(reviewCountdown(createJob({ media_type: 'movie', episodes_unsure: true }), false).held).toBeNull();
	});
});

describe('cancelConfirmMessage', () => {
	it('is the question, then what happens to the partial rip', () => {
		const wording = cancelWording({ ejects: false, previouslyRipped: true, fromIso: false });
		expect(cancelConfirmMessage(wording, null)).toBe(
			'Abandon this job? Any partial rip in the raw folder is removed too, unless Settings > Ripping > Raw files says to keep it.'
		);
		expect(cancelConfirmMessage(wording, false)).toBe(
			'Abandon this job? Any partial rip in the raw folder is kept (Settings > Ripping > Raw files).'
		);
	});
});
