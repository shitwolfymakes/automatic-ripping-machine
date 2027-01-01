import type { TrackView } from '$lib/types/api.gen';
import { showsStageLine } from './staging';

type AttentionTrack = Pick<TrackView, 'status' | 'can_cancel_rip' | 'stage' | 'transcode_status'>;

/**
 * A title whose job row shows work under way or a failure: its rip running, still cancellable or failed, its
 * staging copy not yet staged, or its transcode running or failed. A closed fold never hides such a row.
 */
export function needsAttention(track: AttentionTrack): boolean {
	return (
		track.status === 'in_progress' ||
		track.status === 'failed' ||
		!!track.can_cancel_rip ||
		showsStageLine(track.stage) ||
		track.transcode_status === 'in_progress' ||
		track.transcode_status === 'failed'
	);
}
