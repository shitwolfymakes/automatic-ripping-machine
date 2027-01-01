import type { TrackView, ScanTitle, TrackRole, TitleClass } from '$lib/types/api.gen';
import { UNRIPPABLE_LABEL, sourceName, titleClassLabel, type RefIndex, type TitleClassLabel } from './title-class';
import { trackSizeLabel } from '$lib/jobs/track-fields';
import { formatBytes } from '$lib/utils/format';
import { TRACK_ROLE_LABEL, extraRoleLabel } from './track-roles';
import { parseTitleRef } from './version-sets';

// One row shape covering both review-card lifecycle stages. A row is editable iff
// it has a real materialized-track id; scanned-title rows (trackId === null) are
// read-only.
export type ReviewRow = {
	index: number;
	durationSeconds: number | null;
	/** What the Source column names: the ripped file, the playlist, the stream file, else the title number. */
	sourceName: string;
	/** The `source_ref` of this row's title, which a copy's `classRef` points at. */
	sourceRef: string;
	titleClass: TitleClass | null;
	classRef: string | null;
	classLabel: TitleClassLabel | null;
	/** The actual size once ripped, else the scan estimate with a leading ~; '-' when unknown. */
	sizeLabel: string;
	trackId: string | null;
	title: string | null;
	year: number | null;
	episodeNumber: number | null;
	/** The placed episode's name, shown beside the number as on the job page. */
	episodeName: string | null;
	/** What the title is once a source or the operator has said: an extra is placed without an episode. */
	role: TrackRole | null;
	excluded: boolean;
	/** The angle the ref names (`00334.mpls:2`), null for a title without angles. */
	angle: number | null;
	/** The title plays a 3D view. */
	stereo3d: boolean;
	/** MakeMKV's list does not hold the title: it cannot be ripped. */
	unrippable: boolean;
	/**
	 * What a video title's output is (the film, an episode, a kind of extra), as the backend settles it; null for a
	 * scan title and for a track that is not a video title.
	 */
	category: TrackRole | null;
	/** The name the title takes among the kept versions of one film, else null. */
	versionName: string | null;
};

export function trackToRow(t: TrackView, refIndex: RefIndex): ReviewRow {
	return {
		index: t.index,
		// The post-rip actual, else the scan-time estimate: a track waiting to rip has a length too.
		durationSeconds: t.duration_seconds ?? t.expected_duration_seconds ?? null,
		sourceName: sourceName(t),
		sourceRef: t.source_ref,
		titleClass: t.title_class ?? null,
		classRef: t.title_class_ref ?? null,
		classLabel: titleClassLabel(t, refIndex),
		sizeLabel: trackSizeLabel(t),
		trackId: t.id,
		title: t.title ?? null,
		year: t.year ?? null,
		episodeNumber: t.episode_number ?? null,
		episodeName: t.episode_name ?? null,
		role: t.role ?? null,
		excluded: t.excluded ?? false,
		angle: parseTitleRef(t.source_ref)?.angle ?? null,
		stereo3d: t.stereo_3d ?? false,
		unrippable: t.unrippable ?? false,
		category: t.kind === 'video_title' ? (t.category ?? null) : null,
		versionName: t.version_name ?? null
	};
}

export function scanTitleToRow(s: ScanTitle): ReviewRow {
	return {
		index: s.index,
		durationSeconds: s.duration_seconds,
		sourceName: sourceName({
			output_path: null,
			playlist_name: s.playlist_name,
			source_file: s.source_file,
			source_ref: String(s.index)
		}),
		sourceRef: String(s.index),
		titleClass: null,
		classRef: null,
		classLabel: null,
		sizeLabel: s.size_bytes == null ? '-' : `~${formatBytes(s.size_bytes)}`,
		trackId: null,
		title: null,
		year: null,
		episodeNumber: null,
		episodeName: null,
		role: null,
		excluded: false,
		angle: s.angle ?? null,
		stereo3d: s.stereo_3d ?? false,
		unrippable: false,
		category: null,
		versionName: null
	};
}

// The classes a title of its own can have: its row says what it is filed as.
const OWN_CLASSES = new Set<TitleClass | null>([null, 'primary', 'edition']);

/**
 * What a film's row says it is: the film (by its version name when the job keeps more than one version)
 * or the kind of extra, which the row's category select shows as Auto. Null on a series, for an episode, for a
 * title with no category, and for a copy or version, whose class label says what it is.
 */
export function categoryText(
	row: Pick<ReviewRow, 'category' | 'versionName' | 'titleClass'>,
	isTv: boolean
): string | null {
	if (isTv || !row.category || row.category === 'episode' || !OWN_CLASSES.has(row.titleClass)) return null;
	return row.category === 'main' ? (row.versionName ?? TRACK_ROLE_LABEL.main) : TRACK_ROLE_LABEL[row.category];
}

/** The role's label for a row placed without an episode number, else null. */
export function nonEpisode(row: { role: string | null; episodeNumber: number | null }): string | null {
	return row.episodeNumber == null && row.role ? extraRoleLabel(row.role) : null;
}

export interface RowChip {
	testid: string;
	text: string;
	tone: 'plain' | 'info' | 'warning';
}

type FactRow = Pick<ReviewRow, 'angle' | 'classLabel' | 'stereo3d' | 'unrippable'>;

/**
 * The chips that tell a title from its siblings on the disc: the angle a ref names when the class label
 * does not, 3D, and a title MakeMKV cannot rip. The job page's Tracks table shows these beside its own
 * category label.
 */
export function factChips(row: FactRow): RowChip[] {
	const chips: RowChip[] = [];
	if (row.angle && !row.classLabel) chips.push({ testid: 'track-angle', text: `Angle ${row.angle}`, tone: 'info' });
	if (row.stereo3d) chips.push({ testid: 'track-3d', text: '3D', tone: 'info' });
	if (row.unrippable) chips.push({ testid: 'track-unrippable', text: UNRIPPABLE_LABEL, tone: 'warning' });
	return chips;
}

/** The review card's chips: what a film's row is (`categoryText`), then the fact chips. */
export function rowChips(
	row: FactRow & Pick<ReviewRow, 'category' | 'versionName' | 'titleClass'>,
	isTv: boolean
): RowChip[] {
	const category = categoryText(row, isTv);
	const lead: RowChip[] = category ? [{ testid: 'track-feature-label', text: category, tone: 'plain' }] : [];
	return [...lead, ...factChips(row)];
}
