// The review card's text, and the review banner's state, built from the job's.
import type { ReviewGate } from '$lib/jobs/review-gate';
import { heldReportOf } from '$lib/jobs/review';
import type { JobView, ScanFailureReason, TitlesReadView } from '$lib/types/api.gen';
import type { EpisodeStatus } from '$lib/episodes/status';
import { videoTypeLabel } from '$lib/jobs/fields';
import { providerLabel } from '$lib/settings/provider-labels';
import type { DriveSummary } from '$lib/api/dashboard';
import { liveSource } from '$lib/drives/summary';
import { discTypeLabel, videoKindOf } from '$lib/jobs/type';
import { sessionDisplayName } from '$lib/sessions/parked-session';
import type { IconName } from '$lib/ui/icons/icon-names';
import type { BannerTone } from '$lib/ui/banner';
import { PARTIAL_RIP_SUBJECT, rawFolderDeleteNote } from '$lib/jobs/raw-delete-note';

/** The job states that decide the review banner. */
export interface StatusLabelFlags {
	/** The disc was ripped before. */
	previouslyRipped: boolean;
	/** An identity suggestion is waiting to be confirmed. */
	suggestion: boolean;
	/** The job is at the review gate. */
	reviewGate: boolean;
	/** The rip is done and a session can be applied. */
	postRip: boolean;
	/** The rip is done but the disc still has no identity. */
	rippedNeedsIdentity: boolean;
	/** Where MakeMKV's title read stands; absent reads as ready. */
	titles?: TitlesReadView['state'];
	/** Why a failed title read failed, when the Backend said. */
	failureReason?: ScanFailureReason;
	/** The review countdown is running (not paused or held). */
	counting: boolean;
}

/** What the review banner offers: the caller's start buttons, Abandon, the match's Use and Search, Apply session. */
export type ReviewBannerAction = 'start' | 'abandon' | 'use-match' | 'search' | 'apply-session';

/** The review banner for a state: its tone, icon, wording and the actions it carries. */
export interface ReviewBannerSpec {
	tone: BannerTone;
	icon: IconName;
	/** The icon's filled form. */
	filled: boolean;
	headline: string;
	/** The line under the headline; null when the caller supplies it (the earlier rip's line, the match). */
	detail: string | null;
	actions: ReviewBannerAction[];
	/** The review countdown sits on the headline's line. */
	countdown: boolean;
}

const BARE: Pick<ReviewBannerSpec, 'filled' | 'detail' | 'actions' | 'countdown'> = {
	filled: false,
	detail: null,
	actions: [],
	countdown: false
};

const PREVIOUSLY_RIPPED: ReviewBannerSpec = {
	...BARE,
	tone: 'warning',
	icon: 'pause-circle',
	filled: true,
	headline: 'Already ripped. Rip it again, or abandon?',
	actions: ['start', 'abandon']
};
const TITLES_FAILED: ReviewBannerSpec = {
	...BARE,
	tone: 'danger',
	icon: 'stop-octagon',
	headline: 'MakeMKV cannot read this disc',
	detail: 'Retry the title read, or abandon the job.',
	actions: ['start', 'abandon']
};
// An expired MakeMKV refuses every read, so its banner does not point at Retry.
const TITLES_FAILED_EXPIRED: ReviewBannerSpec = {
	...TITLES_FAILED,
	detail: 'MakeMKV has expired and reads no disc until it is updated.'
};
// The ripper's countdown runs through the read, so the banner keeps it and its Pause.
const TITLES_PENDING: ReviewBannerSpec = {
	...BARE,
	tone: 'info',
	icon: 'loader',
	headline: 'Reading titles with MakeMKV',
	countdown: true
};
const TITLES_PENDING_COUNTING: ReviewBannerSpec = {
	...TITLES_PENDING,
	detail: 'The rip starts on its own once the titles are read and the countdown has run out.'
};
const READY: ReviewBannerSpec = {
	...BARE,
	tone: 'info',
	icon: 'play-circle',
	headline: 'Ready',
	detail: 'Review the titles, then start the rip.',
	actions: ['start'],
	countdown: true
};
const READY_COUNTING: ReviewBannerSpec = {
	...READY,
	headline: 'Ready. Ripping starts in',
	detail: 'Review the titles now, or let it start on its own.'
};
const POST_RIP: ReviewBannerSpec = {
	...BARE,
	tone: 'info',
	icon: 'check-circle',
	headline: 'Ripped. Choose a session to transcode with',
	actions: ['apply-session']
};
const NEEDS_IDENTITY: ReviewBannerSpec = {
	...BARE,
	tone: 'warning',
	icon: 'question-circle',
	headline: 'Ripped, but not identified',
	detail: 'Search for the title so the files can be named and filed.',
	actions: ['search']
};
const AWAITING: ReviewBannerSpec = { ...BARE, tone: 'info', icon: 'clock', headline: 'Awaiting review' };
const HELD_MATCH: ReviewBannerSpec = {
	...BARE,
	tone: 'info',
	icon: 'search',
	headline: 'ARM found a match. Use it, or search?',
	actions: ['use-match', 'search']
};
const SHORTLIST: ReviewBannerSpec = {
	...BARE,
	tone: 'info',
	icon: 'search',
	headline: 'Several titles fit this disc',
	actions: ['search']
};

/** The held match's banner; a shortlist of close titles keeps its table under the headline and offers Search alone. */
export function suggestionBanner(shortlist: boolean): ReviewBannerSpec {
	return shortlist ? SHORTLIST : HELD_MATCH;
}

/**
 * The review banner for the first flag that applies, in this order: a failed title read (its banner has
 * Retry and Abandon, not the Rip again a held repeat disc offers), the hold on a disc ripped before, a held
 * match, a running title read, the review gate, the finished rip waiting for a session, the finished rip
 * without an identity, and otherwise Awaiting review. The gate's and the running read's banners name the
 * automatic start only while the countdown runs.
 */
export function reviewBanner(flags: StatusLabelFlags): ReviewBannerSpec {
	if (flags.titles === 'failed')
		return flags.failureReason === 'makemkv_expired' ? TITLES_FAILED_EXPIRED : TITLES_FAILED;
	if (flags.previouslyRipped) return PREVIOUSLY_RIPPED;
	if (flags.suggestion) return HELD_MATCH;
	if (flags.titles === 'pending') return flags.counting ? TITLES_PENDING_COUNTING : TITLES_PENDING;
	if (flags.reviewGate) return flags.counting ? READY_COUNTING : READY;
	if (flags.postRip) return POST_RIP;
	if (flags.rippedNeedsIdentity) return NEEDS_IDENTITY;
	return AWAITING;
}

/** The card section the banner's Search opens: the title search on a video disc, the music search on a CD, none on any other disc. */
export function reviewSearchSection(isVideo: boolean, isMusic: boolean): 'title' | 'music' | null {
	if (isMusic) return 'music';
	return isVideo ? 'title' : null;
}

/** The job's part of the review flags: the hold on a disc ripped before, the title read, the countdown. */
export interface ReviewFlagInputs {
	previouslyRipped: boolean;
	/** The title read, or undefined where it no longer decides anything (the rip has started or ended). */
	titlesRead: TitlesReadView | undefined;
	counting: boolean;
}

/** The review flags for a job at the gate `gate` describes. */
export function reviewFlags(
	job: JobView,
	gate: Pick<ReviewGate, 'isReviewGate' | 'isPostRip' | 'rippedNeedsIdentity'>,
	inputs: ReviewFlagInputs
): StatusLabelFlags {
	return {
		previouslyRipped: inputs.previouslyRipped,
		suggestion: !!heldReportOf(job),
		reviewGate: gate.isReviewGate,
		postRip: gate.isPostRip,
		rippedNeedsIdentity: gate.rippedNeedsIdentity,
		titles: inputs.titlesRead?.state,
		failureReason: inputs.titlesRead?.failure?.reason,
		counting: inputs.counting
	};
}

/** The review countdown's state: why the ripper holds it, and whether it is frozen. */
export interface ReviewCountdown {
	/** The hold's reason, or null when the ripper is not holding it. */
	held: string | null;
	/** Frozen by a pause or a hold. */
	paused: boolean;
}

/**
 * The review countdown for a job; `paused` is the global pause or the
 * disc's own. The ripper holds it while a TV video disc's episode
 * placement is a guess; the page only says so.
 */
export function reviewCountdown(
	job: Pick<JobView, 'disc_type' | 'media_type' | 'episodes_unsure'>,
	paused: boolean
): ReviewCountdown {
	const held =
		videoKindOf(job.disc_type, job.media_type).isTv && job.episodes_unsure ? 'Held: episodes are a guess' : null;
	return { held, paused: paused || !!held };
}

/** Why Start is off while MakeMKV's title read is not done; null when the titles are in. */
export function startBlockedReason(titles: TitlesReadView['state'] | undefined): string | null {
	if (titles === 'pending') return 'Waiting for MakeMKV to read the disc';
	if (titles === 'failed') return 'MakeMKV could not read this disc';
	return null;
}

// Failures whose backend sentence already tells the operator to retry or eject.
const SELF_EXPLAINED_FAILURES: ReadonlySet<ScanFailureReason> = new Set(['no_disc', 'drive_busy']);

/**
 * What the operator can do about a failed title read, shown after the
 * backend's sentence; null when that sentence already says it. The
 * whole-disc copies are named only where they are offered.
 */
export function titlesFailedNote(reason: ScanFailureReason | undefined, wholeDisc: boolean): string | null {
	if (reason && SELF_EXPLAINED_FAILURES.has(reason)) return null;
	// An expired MakeMKV refuses every read until the image is updated, so a
	// retry is not among the ways out.
	const retry = reason === 'makemkv_expired' ? '' : 'Retry the title read, ';
	if (!wholeDisc) return retry ? `${retry}or eject to end this job.` : 'Until then, eject to end this job.';
	const copies = 'rip the whole disc as a data disc or an ISO dump, or eject to end this job. ';
	const lead = retry ? retry + copies : 'Until then, ' + copies;
	return lead + 'A whole-disc copy takes what the drive returns, so it may still be encrypted.';
}

/** The Cancel button's wording, and its confirmation's. */
export interface CancelWording {
	/** The action row's button. */
	button: string;
	/** The button's hover title; none when the button says it all. */
	buttonTitle: string | undefined;
	title: string;
	question: string;
	confirmLabel: string;
}

/**
 * Cancel ejects a disc MakeMKV could not read and abandons a held repeat
 * disc (the banner's word for it); an ISO rip's question names the virtual
 * drive it removes.
 */
export function cancelWording(flags: { ejects: boolean; previouslyRipped: boolean; fromIso: boolean }): CancelWording {
	const buttonTitle = flags.fromIso ? 'Cancel the rip and remove the virtual drive' : undefined;
	if (flags.ejects) {
		return {
			button: 'Eject',
			buttonTitle: buttonTitle ?? 'Eject the disc and end this job',
			title: 'Eject disc',
			question: 'Eject the disc and end this job?',
			confirmLabel: 'Eject'
		};
	}
	const verb = flags.previouslyRipped ? 'Abandon' : 'Cancel';
	return {
		button: verb,
		buttonTitle,
		title: `${verb} job`,
		question: flags.fromIso ? 'Cancel this rip and remove the virtual drive?' : `${verb} this job?`,
		confirmLabel: flags.previouslyRipped ? 'Abandon' : 'Cancel job'
	};
}

/** The Cancel confirmation's body: its question, then what the raw-files setting does to the partial rip. */
export function cancelConfirmMessage(wording: CancelWording, removeRaw: boolean | null): string {
	return `${wording.question} ${rawFolderDeleteNote(removeRaw, PARTIAL_RIP_SUBJECT)}`;
}

/**
 * "TMDb, 4 of 6 titles" under a running match; parts it doesn't know yet are
 * left out, and nothing known gives null.
 */
export function episodeMatchingDetail(row: Pick<EpisodeStatus, 'source' | 'total' | 'unmatched'>): string | null {
	const { source, total, unmatched } = row;
	const counts = total && unmatched != null ? `${total - unmatched} of ${total} titles` : null;
	return [source, counts].filter(Boolean).join(', ') || null;
}

/** The year, or "1974-1975" when the end year is set and differs. */
function yearSpan(year: number | null | undefined, endYear: number | null | undefined): string | null {
	if (!year) return null;
	if (endYear && endYear !== year) return `${year}-${endYear}`;
	return `${year}`;
}

/** "TV Series" on TV, else the video type's label; null with neither. */
function matchKind(isTv: boolean, videoType: string | undefined): string | null {
	if (isTv) return 'TV Series';
	if (videoType) return videoTypeLabel(videoType);
	return null;
}

/**
 * The SHOW / MATCH row's trailing detail: "TV Series, 1974-1975" or
 * "Movie, 1999". Off TV the type is the job meta's video_type, which
 * is the job's media_type; with none, only the year shows.
 */
export function matchDetailLine(
	job: Pick<JobView, 'year' | 'metadata_json'>,
	isTv: boolean,
	videoType: string | undefined
): string {
	const facts = (job.metadata_json?.identity as { facts?: { end_year?: number | null } } | undefined)?.facts;
	return [matchKind(isTv, videoType), yearSpan(job.year, facts?.end_year)].filter(Boolean).join(', ');
}

/**
 * A match without an IMDb id names the provider that made it; a hand-set
 * title has none.
 */
export function matchProviderLabel(job: Pick<JobView, 'metadata_json'>): string | null {
	const provider = (job.metadata_json?.identity as { provider?: string } | undefined)?.provider;
	if (!provider || provider === 'manual') return null;
	return providerLabel(provider);
}

/** "Disc 1/4", "Disc 2" with no total, or null with no disc number. */
function discNumberText(discNumber: JobView['disc_number'], discTotal: JobView['disc_total']): string | null {
	if (discNumber == null) return null;
	if (discTotal == null) return `Disc ${discNumber}`;
	return `Disc ${discNumber}/${discTotal}`;
}

/**
 * The disc facts row's text, like "Blu-ray, Disc 1/4, 6 titles", leaving out
 * the parts that are empty.
 */
export function discFactsLine(
	job: Pick<JobView, 'disc_type' | 'disc_number' | 'disc_total'>,
	titleCount: number | undefined
): string {
	return [
		discTypeLabel(job.disc_type),
		discNumberText(job.disc_number, job.disc_total),
		titleCount ? `${titleCount} titles` : null
	]
		.filter(Boolean)
		.join(', ');
}

/** The source row: what the disc came from, and its name. */
export interface SourceRow {
	label: string;
	value: string;
}

const SOURCE_KIND_LABEL: Record<'iso' | 'folder', string> = { iso: 'ISO', folder: 'Folder' };

/**
 * The source row names what the disc came from: a folder, an ISO, or a drive.
 * A virtual drive that has retired reads as a drive. With no record for the
 * drive, the value falls back to the job's raw drive id.
 */
export function reviewSourceRow(job: Pick<JobView, 'drive_id'>, drive: DriveSummary | null | undefined): SourceRow {
	const live = liveSource(drive);
	if (live) return { label: SOURCE_KIND_LABEL[live.source], value: live.name };
	return { label: 'Drive', value: drive?.name ?? (job.drive_id || '') };
}

/** The applied session's text: the parked line, else the pending session's name. */
export function appliedSessionName(
	parkedLine: string | null,
	pendingSessionId: string | undefined,
	names: Map<string, string>
): string | null {
	if (parkedLine != null) return parkedLine;
	if (!pendingSessionId) return null;
	return sessionDisplayName(pendingSessionId, names);
}
