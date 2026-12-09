import type { TitleClass, TrackView } from '$lib/types/api.gen';
import { formatBytes, formatMinSec, formatTrackDuration } from '$lib/utils/format';
import type { TitleFamily, TitleSummary } from './title-groups';
import { parseTitleRef } from './version-sets';

/** A disc with at least this many decoy rows collapses them into one disclosure row. */
export const DECOY_GROUP_MIN = 3;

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

/** Maps a `title_class_ref` (the kept title's source_ref) to the row number the table shows, or null. */
export type RefIndex = (ref: string) => number | null;

export interface DecoyGroup<T> {
	decoyGroup: true;
	ref: string | null;
	members: T[];
}

interface Classed {
	titleClass: TitleClass | null;
	classRef: string | null;
	sourceRef: string;
}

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

function editionText(track: LabelTrack): string {
	const secs = track.duration_seconds ?? track.expected_duration_seconds;
	return secs ? `Edition (${formatTrackDuration(secs)})` : 'Edition';
}

/** The chip a row carries for what the classifier made of it; null for a plain title. */
export function titleClassLabel(track: LabelTrack, refIndex: RefIndex): TitleClassLabel | null {
	const of = refText(track.title_class_ref, refIndex);
	switch (track.title_class) {
		case 'edition':
			return { text: editionText(track), tone: 'info' };
		case 'duplicate':
			return { text: isRawStream(track) ? `Copy of ${of} (stream file)` : `Copy of ${of}`, tone: 'muted' };
		case 'decoy':
			return { text: `Decoy playlist of ${of}`, tone: 'muted' };
		case 'variant':
			return {
				text: track.playlist_name
					? `${of} with an extra clip; the disc names it ${track.playlist_name}`
					: `${of} with an extra clip`,
				tone: 'muted'
			};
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

/**
 * What the Source column names: the ripped file, else the whole ref of an angle (`00334.mpls:2`, so two
 * angles of one playlist differ), else the playlist, the stream file, the ref.
 */
export function sourceName(
	track: Pick<TrackView, 'playlist_name' | 'source_file' | 'output_path' | 'source_ref'>
): string {
	if (track.output_path) return track.output_path;
	if (parseTitleRef(track.source_ref)?.angle) return track.source_ref;
	return track.playlist_name || track.source_file || track.source_ref;
}

/** The disclosure row's text: "298 decoy playlists of #0 (unticked)", or "(N ticked)" when some are on. */
export function decoyGroupText(count: number, ticked: number, of: string): string {
	const noun = count === 1 ? 'decoy playlist' : 'decoy playlists';
	return `${count} ${noun} of ${of} (${ticked > 0 ? `${ticked} ticked` : 'unticked'})`;
}

export function isDecoyGroup<T>(item: T | DecoyGroup<T>): item is DecoyGroup<T> {
	return (item as DecoyGroup<T>).decoyGroup === true;
}

function decoyCounts<T extends Classed>(rows: readonly T[]): Map<string | null, T[]> {
	const byRef = new Map<string | null, T[]>();
	for (const row of rows) {
		if (row.titleClass !== 'decoy') continue;
		byRef.set(row.classRef, [...(byRef.get(row.classRef) ?? []), row]);
	}
	return byRef;
}

/**
 * Collapses the decoys that copy one title into a single group once there are
 * `min` or more of them. The group sits right after the title it copies, else
 * at the end; smaller sets stay as ordinary rows.
 */
export function groupDecoys<T extends Classed>(rows: readonly T[], min: number): (T | DecoyGroup<T>)[] {
	const groups = new Map<string | null, DecoyGroup<T>>();
	for (const [ref, members] of decoyCounts(rows)) {
		if (members.length >= min) groups.set(ref, { decoyGroup: true, ref, members });
	}
	const out: (T | DecoyGroup<T>)[] = [];
	const placed = new Set<string | null>();
	for (const row of rows) {
		if (row.titleClass === 'decoy' && groups.has(row.classRef)) continue;
		out.push(row);
		const group = groups.get(row.sourceRef);
		if (group) {
			out.push(group);
			placed.add(row.sourceRef);
		}
	}
	for (const [ref, group] of groups) if (!placed.has(ref)) out.push(group);
	return out;
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

const KEPT_BECAUSE: Record<string, string> = {
	first_listed: 'because MakeMKV lists it first.',
	playlist_name: 'because the disc names it.',
	thediscdb: 'because TheDiscDB names it the film.'
};

/**
 * Why a kept title was chosen over the playlists with the same clips; `groupSize` is the kept row plus
 * its decoys. Null when no reason is recorded.
 */
export function keptReasonText(track: Pick<TrackView, 'title_class_reason'>, groupSize: number): string | null {
	const reason = track.title_class_reason;
	if (!reason) return null;
	if (reason === 'operator') return 'Chosen by you.';
	const because = KEPT_BECAUSE[reason];
	return because ? `Kept out of ${groupSize} playlists with the same clips, ${because}` : null;
}

/** The summary line's parts: the titles on the disc, what is ripped, and what is left out. A zero count is omitted. */
export function summaryLine(s: TitleSummary): string[] {
	const parts = [plural(s.total, 'title', 'titles') + ' on the disc'];
	if (s.toRip > 0) parts.push(`${s.toRip} to rip, about ${formatBytes(s.toRipBytes)}`);
	if (s.otherVersions > 0) parts.push(`${plural(s.otherVersions, 'other version', 'other versions')} of the film`);
	if (s.skipped > 0) {
		const left = [
			s.decoys > 0 ? plural(s.decoys, 'decoy', 'decoys') : '',
			s.copies > 0 ? plural(s.copies, 'copy', 'copies') : '',
			s.notContent > 0 ? `${s.notContent} not content` : ''
		].filter(Boolean);
		parts.push(`${s.skipped} skipped: ${left.join(', ')}`);
	}
	return parts;
}

function secondsOf(t: Pick<TrackView, 'duration_seconds' | 'expected_duration_seconds'>): number {
	return t.duration_seconds ?? t.expected_duration_seconds ?? 0;
}

/** "SPBD Copy Disclaimer Playlist" -> "copy disclaimer": the words between a leading code and "Playlist". */
function nameWords(name: string | null | undefined): string | null {
	const words = /^\S+\s+(.+?)\s+Playlist$/i.exec(name?.trim() ?? '')?.[1];
	return words ? words.toLowerCase() : null;
}

function versionsReason(f: TitleFamily): string {
	const variant = f.members[0];
	const extra = formatMinSec(Math.max(0, secondsOf(variant) - secondsOf(f.parent)), 1);
	const what = nameWords(variant.playlist_name);
	const lead = what ? `with a ${extra} ${what} in front` : `with ${extra} extra in front`;
	const ripped = f.members.some((m) => !m.excluded);
	return `${lead}. ${ripped ? 'Ripped: every version' : 'Not ripped: one per film'}`;
}

/** A family's heading line and what follows it. */
export function familyHeading(f: TitleFamily): { title: string; reason: string } {
	switch (f.kind) {
		case 'versions':
			return {
				title: `${plural(f.members.length, 'other version', 'other versions')} of the film`,
				reason: versionsReason(f)
			};
		case 'skipped': {
			const copies = f.members.filter((t) => t.title_class === 'duplicate').length;
			const decoys = f.members.length - copies;
			const title = [
				decoys > 0 ? plural(decoys, 'decoy playlist', 'decoy playlists') : '',
				copies > 0 ? plural(copies, 'copy', 'copies') : ''
			]
				.filter(Boolean)
				.join(' and ');
			return { title, reason: 'Never ripped' };
		}
		case 'copies':
			return {
				title: `${plural(f.members.length, 'copy', 'copies')} of #${f.parent.index}`,
				reason: 'the same clips in the same order. Never ripped'
			};
	}
}

/** What a not-content row is: a loop or a clip another title already plays. */
export function notContentText(
	track: Pick<TrackView, 'title_class' | 'title_class_ref'>,
	refIndex: RefIndex
): { title: string; detail: string } {
	if (track.title_class === 'repeat') {
		return {
			title: 'Repeated clip',
			detail: `One clip that ${refText(track.title_class_ref, refIndex)} already plays`
		};
	}
	return { title: 'Loop', detail: 'One short clip played over and over' };
}
