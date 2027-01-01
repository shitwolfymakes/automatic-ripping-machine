import type { RipPlanView, TrackView } from '$lib/types/api.gen';
import { ripsWholeDisc, type ModeJob } from './rip-mode';
import { formatBytes, formatMinSec } from '$lib/utils/format';
import type { RipCounts, TitleFamily, TitleSummary } from './title-groups';
import { parseTitleRef } from './version-sets';

export interface TitleClassLabel {
	text: string;
	tone: 'info' | 'muted';
}

type LabelTrack = Pick<
	TrackView,
	| 'title_class'
	| 'title_class_ref'
	| 'source_ref'
	| 'source_file'
	| 'playlist_name'
	| 'duration_seconds'
	| 'expected_duration_seconds'
	| 'stereo_3d'
>;

/** The label of a title MakeMKV's list does not hold: it is on the disc but cannot be ripped. */
export const NOT_LISTED_LABEL = "Not in MakeMKV's list";

/** A title with its year after it in parentheses; 'Untitled' when there is none. */
export function titleWithYear(title: string | null | undefined, year: number | null | undefined): string {
	const text = title || 'Untitled';
	return year ? `${text} (${year})` : text;
}

/** Maps a `title_class_ref` (the kept title's source_ref) to the row number the table shows, or null. */
export type RefIndex = (ref: string) => number | null;

/** The lookup `titleClassLabel` needs, built from the tracks of one job. */
export function refIndexOf(tracks: readonly Pick<TrackView, 'source_ref' | 'index'>[]): RefIndex {
	const byRef = new Map(tracks.map((t) => [t.source_ref, t.index]));
	return (ref) => byRef.get(ref) ?? null;
}

/** How a label names the title a copy points at: `#N`, else "title <ref>", else "another title". */
export function refText(ref: string | null | undefined, refIndex: RefIndex): string {
	if (ref == null) return 'another title';
	const n = refIndex(ref);
	return n == null ? `title ${ref}` : `#${n}`;
}

/** A source_file ending ".m2ts" with no playlist: the raw stream file rather than a playlist. */
export function isRawStream(track: Pick<TrackView, 'source_file' | 'playlist_name'>): boolean {
	return !track.playlist_name && !!track.source_file?.toLowerCase().endsWith('.m2ts');
}

/** The chip a row carries for what the classifier made of it; null for a plain title or an edition (its name
 * shows in the Edition column). */
export function titleClassLabel(track: LabelTrack, refIndex: RefIndex): TitleClassLabel | null {
	const of = refText(track.title_class_ref, refIndex);
	switch (track.title_class) {
		case 'duplicate':
			return { text: isRawStream(track) ? `Copy of ${of} (stream file)` : `Copy of ${of}`, tone: 'muted' };
		case 'decoy':
			return { text: `Decoy playlist of ${of}`, tone: 'muted' };
		case 'variant':
			return { text: `${of} plus a short extra`, tone: 'muted' };
		case 'angle': {
			const angle = parseTitleRef(track.source_ref)?.angle;
			return { text: angle ? `Angle ${angle} of ${of}` : `Other angle of ${of}`, tone: 'muted' };
		}
		case 'subset':
			return { text: `Shorter cut of ${of}`, tone: 'muted' };
		case 'view':
			return { text: `${track.stereo_3d ? '3D' : '2D'} version of ${of}`, tone: 'muted' };
		default:
			return null;
	}
}

/** The class a label's chip (or badge) carries for its tone; '' for a plain one. */
export function toneClass(label: TitleClassLabel, kind: 'chip' | 'badge' = 'chip'): string {
	return label.tone === 'info' ? `${kind}-info` : '';
}

/**
 * What the Source column names: the ripped file, else the whole ref of an angle (`00334.mpls:2`, so two
 * angles of one playlist differ), else the disc's file (the playlist or the stream), else the title number.
 * A playlist the disc names (`FPL_MainFeature`) carries that name after the file.
 */
export function sourceName(
	track: Pick<TrackView, 'playlist_name' | 'source_file' | 'output_path' | 'source_ref'>
): string {
	if (track.output_path) return track.output_path;
	if (parseTitleRef(track.source_ref)?.angle) return track.source_ref;
	const file = track.source_file || track.source_ref;
	return track.playlist_name ? `${file} (${track.playlist_name})` : file;
}

/** The playlist (or stream file) a title plays; an angle keeps its whole ref so two angles differ. */
export function playlistOf(track: Pick<TrackView, 'source_ref' | 'source_file'>): string {
	if (parseTitleRef(track.source_ref)?.angle) return track.source_ref;
	return track.source_file || track.source_ref;
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

const KEPT_BECAUSE: Record<string, string> = {
	first_listed: 'because MakeMKV lists it first.',
	playlist_name: 'because the disc names it.',
	thediscdb: 'because TheDiscDB names it the film.'
};

/**
 * Why a kept title was chosen over the playlists with the same clips; `groupSize` is the kept row plus
 * its decoys (copies, repeats and alternates are not counted). Null when no reason is recorded or the
 * kept title has no decoys to be chosen over.
 */
export function keptReasonText(track: Pick<TrackView, 'title_class_reason'>, groupSize: number): string | null {
	const reason = track.title_class_reason;
	if (!reason || groupSize < 2) return null;
	if (reason === 'operator') return 'Chosen by you.';
	const because = KEPT_BECAUSE[reason];
	return because ? `Kept out of ${groupSize} playlists with the same clips, ${because}` : null;
}

const RESETTABLE = ['excluded', 'role'] as const;
export type ResettableField = (typeof RESETTABLE)[number];

/** The tick and category the operator set by hand on a title, which the session's rule would otherwise set.
 *  The kept-title pick is not one: it is swapped back with the family's own button. */
export function manualEdits(track: Pick<TrackView, 'identity_provenance'>): ResettableField[] {
	const provenance = track.identity_provenance ?? {};
	return RESETTABLE.filter((field) => provenance[field] === 'manual');
}

/** What rips, and of a whole-disc rip what is transcoded. */
function ripParts(s: TitleSummary, job: ModeJob): string[] {
	if (!ripsWholeDisc(job)) {
		if (job.rip_plan) return job.rip_plan.titles > 0 ? [planText(job.rip_plan, ' to rip')] : [];
		return s.toRip > 0 ? [`${s.toRip} to rip${sizeText(s)}`] : [];
	}
	return [job.rip_plan ? planText(job.rip_plan, ' to rip') : '', s.toRip > 0 ? `${s.toRip} to transcode` : ''].filter(
		Boolean
	);
}

/** The summary line's parts: the titles on the disc, what is ripped, and what is left out. A zero count is omitted.
 *  When the whole disc is ripped, the ticked titles are the ones to transcode. */
export function summaryLine(s: TitleSummary, job: ModeJob): string[] {
	const parts = [plural(s.total, 'title', 'titles') + ' on the disc'];
	parts.push(...ripParts(s, job));
	if (s.otherVersions > 0) parts.push(`${plural(s.otherVersions, 'other version', 'other versions')} of the film`);
	if (s.skipped > 0) {
		const left = [
			s.decoys > 0 ? plural(s.decoys, 'decoy', 'decoys') : '',
			s.copies > 0 ? plural(s.copies, 'copy', 'copies') : '',
			s.notContent > 0 ? `${s.notContent} not content` : ''
		].filter(Boolean);
		// A whole-disc rip may still write these: they are only left out of the transcode.
		parts.push(`${s.skipped} ${ripsWholeDisc(job) ? 'left out' : 'skipped'}: ${left.join(', ')}`);
	}
	return parts;
}

/** "2 ripped, 1 ripping, 3 waiting": the rip counts that are not zero, or '' when all are. */
export function ripCountsLine(c: RipCounts): string {
	const parts: [number, string][] = [
		[c.ripped, 'ripped'],
		[c.ripping, 'ripping'],
		[c.waiting, 'waiting'],
		[c.failed, 'failed']
	];
	return parts
		.filter(([n]) => n > 0)
		.map(([n, word]) => `${n} ${word}`)
		.join(', ');
}

/** ", about 44.1 GB" after a count; nothing when no size is known. */
function sizeText(s: Pick<TitleSummary, 'toRipBytes'>): string {
	return s.toRipBytes > 0 ? `, about ${formatBytes(s.toRipBytes)}` : '';
}

/** "14 to rip, about 43 GB": what a whole-disc rip writes; the size is left off when it is not known. */
function planText(plan: RipPlanView, after: string): string {
	const size = plan.size_bytes ? `, about ${formatBytes(plan.size_bytes)}` : '';
	return `${plan.titles}${after}${size}`;
}

/** The facts' Rip line: "1 of 6, about 8.9 GB", or every title when the whole disc is ripped; the size is left off
 *  when it is not known. */
export function ripCountText(plan: RipPlanView): string {
	if (plan.invocation === 'per_title') return planText(plan, ` of ${plan.disc_titles}`);
	return planText(plan, plan.titles === 1 ? ' title' : ' titles');
}

/** How much longer `a` runs than `b`, in seconds; null when either length is unknown. */
function longerBy(a: TrackView, b: TrackView): number | null {
	const seconds = (t: TrackView) => t.duration_seconds ?? t.expected_duration_seconds;
	const x = seconds(a);
	const y = seconds(b);
	return x == null || y == null ? null : Math.max(0, x - y);
}

/** "SPBD Copy Disclaimer Playlist" -> "copy disclaimer": the words between a leading code and "Playlist". */
function nameWords(name: string | null | undefined): string | null {
	const words = /^\S+\s+(.+?)\s+Playlist$/i.exec(name?.trim() ?? '')?.[1];
	return words ? words.toLowerCase() : null;
}

/** "a, b and c" */
function listed(parts: readonly string[]): string {
	return parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}` : parts.join('');
}

/** How one variant differs: "one with a 1:00 copy disclaimer in front", or "one with 0:45 extra in front". */
function variantText(f: TitleFamily, member: TrackView): string {
	const gap = longerBy(member, f.parent);
	const extra = gap ? formatMinSec(gap, 1) : null;
	const what = nameWords(member.playlist_name);
	if (what) return extra ? `one with a ${extra} ${what} in front` : `one with a ${what} in front`;
	return extra ? `one with ${extra} extra in front` : 'one with an extra in front';
}

/**
 * What the other versions are, each by its class: another angle, the film in 2D or 3D, a shorter cut
 * (without chapters) with its gap, and a longer cut with what is in front of it.
 */
function versionsLead(f: TitleFamily): string {
	const of = (cls: string) => f.members.filter((m) => m.title_class === cls);
	const angles = of('angle').length;
	const subsets = of('subset');
	const parts: string[] = [];
	if (angles > 0) parts.push(angles === 1 ? 'another angle' : `${angles} other angles`);
	for (const view of of('view')) parts.push(`the film in ${view.stereo_3d ? '3D' : '2D'}`);
	if (subsets.length === 1) {
		const gap = longerBy(f.parent, subsets[0]);
		parts.push(gap ? `a ${formatMinSec(gap, 1)} shorter cut` : 'a shorter cut');
	} else if (subsets.length > 1) {
		parts.push(`${subsets.length} shorter cuts`);
	}
	for (const variant of of('variant')) parts.push(variantText(f, variant));
	return listed(parts);
}

function versionsReason(f: TitleFamily): string {
	const ripped = f.members.some((m) => !m.excluded);
	return `${versionsLead(f)}. ${ripped ? 'Ripped: every version' : 'Not ripped: one per film'}`;
}

/** A family's heading line and what follows it. */
export function familyHeading(f: TitleFamily): { title: string; reason: string } {
	switch (f.kind) {
		case 'versions':
			return {
				title: `${plural(f.members.length, 'other version', 'other versions')} of the film`,
				reason: versionsReason(f)
			};
		case 'left-out': {
			const copies = f.members.filter((t) => t.title_class === 'duplicate').length;
			const decoys = f.members.length - copies;
			const title = [
				decoys > 0 ? plural(decoys, 'decoy playlist', 'decoy playlists') : '',
				copies > 0 ? plural(copies, 'copy', 'copies') : ''
			]
				.filter(Boolean)
				.join(' and ');
			const one = f.members.every((t) => t.title_class_ref === f.parent.source_ref);
			return { title: one ? `${title} of #${f.parent.index}` : title, reason: 'Never ripped' };
		}
	}
}

/** What a not-content row is: a loop, a title whose video another title already plays, or a copy of one. */
export function notContentText(
	track: Pick<TrackView, 'title_class' | 'title_class_ref'>,
	refIndex: RefIndex
): { title: string; detail: string } {
	const of = refText(track.title_class_ref, refIndex);
	if (track.title_class === 'repeat') return { title: 'Repeat', detail: `Its video is already in ${of}` };
	if (track.title_class === 'duplicate') return { title: 'Copy', detail: `Same clips as ${of}` };
	return { title: 'Loop', detail: 'One short clip played over and over' };
}
