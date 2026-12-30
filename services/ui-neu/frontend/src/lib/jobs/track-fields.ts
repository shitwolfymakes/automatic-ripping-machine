import type { TrackView } from '$lib/types/api.gen';
import { formatBytes } from '../utils/format';
import { isManual } from './provenance';

const TRACK_KIND_LABELS: Record<string, string> = {
	video_title: 'Video',
	audio_track: 'Audio',
	data_dump: 'Data',
	disc_backup: 'Disc backup'
};

export function trackKindLabel(kind: string | null | undefined): string {
	if (!kind) return '-';
	return TRACK_KIND_LABELS[kind] ?? kind;
}

// True when any track is an episode, has an episode number, or has no role on
// a TV job.
export function isSeriesTrackList(tracks: readonly TrackView[], mediaType: string | null | undefined): boolean {
	return tracks.some((t) => t.role === 'episode' || t.episode_number != null || (t.role == null && mediaType === 'tv'));
}

// Tracks whose episode or role the user set by hand (switching to Movie drops them).
export function handSetTrackCount(tracks: readonly TrackView[]): number {
	return tracks.filter((t) => ['episode_number', 'role'].some((k) => isManual(t.identity_provenance, k))).length;
}

/** The bytes a track takes: the actual size once ripped, else the scan-time estimate; null when neither is known. */
export function trackSizeBytes(
	track: Pick<TrackView, 'size_bytes' | 'expected_size_bytes'>
): { bytes: number; estimated: boolean } | null {
	if (track.size_bytes != null) return { bytes: track.size_bytes, estimated: false };
	if (track.expected_size_bytes != null) return { bytes: track.expected_size_bytes, estimated: true };
	return null;
}

// Actual size once ripped; otherwise the scan-time estimate prefixed with ~.
export function trackSizeLabel(track: TrackView): string {
	const size = trackSizeBytes(track);
	if (size === null) return '-';
	return `${size.estimated ? '~' : ''}${formatBytes(size.bytes)}`;
}
