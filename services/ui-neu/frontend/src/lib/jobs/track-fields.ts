import type { TrackView } from '$lib/types/api.gen';
import { formatBytes } from '../utils/format';

// Tracks whose episode or role the user set by hand (switching to Movie drops them).
export function handSetTrackCount(tracks: readonly TrackView[]): number {
	return tracks.filter((t) => ['episode_number', 'role'].some((k) => t.identity_provenance?.[k] === 'manual')).length;
}

// Actual size once ripped; otherwise the scan-time estimate prefixed with ~.
export function trackSizeLabel(track: TrackView): string {
	if (track.size_bytes != null) return formatBytes(track.size_bytes);
	if (track.expected_size_bytes != null) return `~${formatBytes(track.expected_size_bytes)}`;
	return '-';
}
