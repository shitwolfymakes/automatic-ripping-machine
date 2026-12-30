import type { TrackView } from '$lib/types/api.gen';
import { formatBytes } from '../utils/format';
import { isManual } from './provenance';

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
