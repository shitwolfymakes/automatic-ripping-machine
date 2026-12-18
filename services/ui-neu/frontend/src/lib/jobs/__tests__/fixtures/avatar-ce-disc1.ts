// Avatar Extended Collector's Edition, Blu-ray disc 1, as the classifier now sees it: the three cuts kept, each
// with two copies (MakeMKV skips them), six scenes of the film MakeMKV skips (repeats) and their three copies,
// and two menu loops. From a real job's tracks.
import type { TitleClass, TrackView } from '$lib/types/api.gen';
import { createTrack } from '../../../__fixtures__/job';

type Row = [index: number, ref: string, cls: TitleClass, of: string | null];

const ROWS: Row[] = [
	[0, '00001.mpls', 'edition', null],
	[1, '00002.mpls', 'edition', null],
	[2, '00003.mpls', 'edition', null],
	[3, '00004.mpls', 'loop', null],
	[4, '00005.mpls', 'repeat', '00002.mpls'],
	[5, '00006.mpls', 'repeat', '00001.mpls'],
	[6, '00013.mpls', 'repeat', '00001.mpls'],
	[7, '00022.mpls', 'repeat', '00001.mpls'],
	[8, '00023.mpls', 'repeat', '00001.mpls'],
	[9, '00037.mpls', 'duplicate', '00022.mpls'],
	[10, '00038.mpls', 'repeat', '00003.mpls'],
	[11, '00039.mpls', 'duplicate', '00006.mpls'],
	[12, '00041.mpls', 'duplicate', '00013.mpls'],
	[13, '00720.mpls', 'loop', null],
	[14, '00800.mpls', 'duplicate', '00001.mpls'],
	[15, '00801.mpls', 'duplicate', '00002.mpls'],
	[16, '00802.mpls', 'duplicate', '00003.mpls'],
	[17, '00850.mpls', 'duplicate', '00001.mpls'],
	[18, '00851.mpls', 'duplicate', '00002.mpls'],
	[19, '00852.mpls', 'duplicate', '00003.mpls']
];

export function avatarDisc1Tracks(): TrackView[] {
	return ROWS.map(([index, ref, cls, of]) => {
		const cut = cls === 'edition';
		return createTrack({
			id: `trk_${index}`,
			index,
			kind: 'video_title',
			source_ref: ref,
			source_file: ref,
			title_class: cls,
			title_class_ref: of,
			category: cut ? 'main' : 'extra',
			excluded: !cut,
			unrippable: !cut,
			duration_seconds: cut ? 9702 : 616
		});
	});
}
