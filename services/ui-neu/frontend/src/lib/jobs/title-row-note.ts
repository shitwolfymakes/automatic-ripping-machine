import type { TrackView } from '$lib/types/api.gen';
import { factChips, trackToRow } from '$lib/jobs/review-rows';
import { manualEdits, titleClassLabel, type RefIndex } from '$lib/jobs/title-class';
import type { RowNote } from '$lib/jobs/title-groups';

/** What a title row shows beneath its name when no reason or Choose another applies: its class label, hand edits and fact chips. */
export function plainRowNote(track: TrackView, refIndex: RefIndex): RowNote {
	return {
		reason: null,
		chooseAnother: null,
		edits: manualEdits(track),
		label: titleClassLabel(track, refIndex),
		facts: factChips(trackToRow(track, refIndex))
	};
}
