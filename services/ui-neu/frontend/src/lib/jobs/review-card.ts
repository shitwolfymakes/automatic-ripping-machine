// The review card's text, built from the job's state.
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

/** The job states that decide the review card's status label. */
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
}

/** The review status bar's wording and the icon that names the same state. */
export interface ReviewStatus {
	label: string;
	icon: IconName;
}

/** The status bar's wording and icon for the first flag that applies, in this order. */
export function reviewStatus(flags: StatusLabelFlags): ReviewStatus {
	if (flags.previouslyRipped) return { label: 'Already ripped: Rip again or Abandon', icon: 'refresh' };
	if (flags.titles === 'failed') return { label: 'MakeMKV cannot read this disc', icon: 'stop-octagon' };
	if (flags.suggestion) return { label: 'Confirm the title: use it or search', icon: 'question-circle' };
	if (flags.titles === 'pending') return { label: 'Reading titles with MakeMKV...', icon: 'loader' };
	if (flags.reviewGate) return { label: 'Ready: Review & Start', icon: 'play-circle' };
	if (flags.postRip) return { label: 'Ripped: Apply Session', icon: 'check-circle' };
	if (flags.rippedNeedsIdentity) return { label: 'Ripped: Needs Identity', icon: 'tag' };
	return { label: 'Awaiting Review', icon: 'clock' };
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
	/** The line under the headline; null when the caller supplies it (the earlier rip's line). */
	detail: string | null;
	actions: ReviewBannerAction[];
}

/**
 * The review banner for the first flag that applies, in reviewStatus's order. A disc ripped before is a
 * decision: rip it again or abandon. Every other state is the status bar's wording as an info headline
 * with no actions, until each gets its own banner.
 */
export function reviewBanner(flags: StatusLabelFlags): ReviewBannerSpec {
	if (flags.previouslyRipped) {
		return {
			tone: 'warning',
			icon: 'pause-circle',
			filled: true,
			headline: 'Already ripped. Rip it again, or abandon?',
			detail: null,
			actions: ['start', 'abandon']
		};
	}
	const status = reviewStatus(flags);
	return { tone: 'info', icon: status.icon, filled: false, headline: status.label, detail: null, actions: [] };
}

/** The review flags for a job at the gate `gate` describes; `previouslyRipped` is whether it matched an earlier rip. */
export function reviewFlags(
	job: JobView,
	gate: Pick<ReviewGate, 'isReviewGate' | 'isPostRip' | 'rippedNeedsIdentity'>,
	previouslyRipped: boolean,
	titles: TitlesReadView['state'] | undefined
): StatusLabelFlags {
	return {
		previouslyRipped,
		suggestion: !!heldReportOf(job),
		reviewGate: gate.isReviewGate,
		postRip: gate.isPostRip,
		rippedNeedsIdentity: gate.rippedNeedsIdentity,
		titles
	};
}

/** The status bar's state for a job at the gate `gate` describes. */
export function reviewStatusOf(
	job: JobView,
	gate: Pick<ReviewGate, 'isReviewGate' | 'isPostRip' | 'rippedNeedsIdentity'>,
	previouslyRipped: boolean,
	titles: TitlesReadView['state'] | undefined
): ReviewStatus {
	return reviewStatus(reviewFlags(job, gate, previouslyRipped, titles));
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
