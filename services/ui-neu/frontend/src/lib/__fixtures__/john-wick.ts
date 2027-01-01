import type { TitleClass, TrackRole, TrackView } from '$lib/types/api.gen';

const FILM = '00006.mpls';
const FILM_BYTES = 33264433152;

interface Spec {
	index: number;
	ref: string;
	cls: TitleClass;
	of?: string | null;
	name?: string | null;
	secs: number;
	bytes: number;
	excluded: boolean;
	unrippable?: boolean;
	category: TrackRole;
	reason?: 'first_listed';
}

// The disc's listed titles, with the classes the classifier now gives them. The 298 decoys of the
// film that are not listed here are generated in johnWickTracks().
const LISTED: Spec[] = [
	{
		index: 0,
		ref: '00003.mpls',
		cls: 'loop',
		secs: 22034,
		bytes: 53281935360,
		excluded: true,
		unrippable: true,
		category: 'main'
	},
	{
		index: 1,
		ref: FILM,
		cls: 'primary',
		secs: 6073,
		bytes: FILM_BYTES,
		excluded: false,
		category: 'main',
		reason: 'first_listed'
	},
	{
		index: 72,
		ref: '00276.mpls',
		cls: 'duplicate',
		of: FILM,
		secs: 6073,
		bytes: FILM_BYTES,
		excluded: true,
		unrippable: true,
		category: 'main'
	},
	{
		index: 132,
		ref: '00451.mpls',
		cls: 'primary',
		name: 'SF_also_from_lge_0',
		secs: 481,
		bytes: 1145456640,
		excluded: false,
		category: 'extra'
	},
	{
		index: 133,
		ref: '00456.mpls',
		cls: 'variant',
		of: FILM,
		name: 'SPBD Copy Disclaimer Playlist',
		secs: 6133,
		bytes: 33354270720,
		excluded: true,
		category: 'main'
	},
	{
		index: 214,
		ref: '00700.mpls',
		cls: 'duplicate',
		of: '00451.mpls',
		secs: 481,
		bytes: 1145456640,
		excluded: true,
		unrippable: true,
		category: 'extra'
	},
	{
		index: 215,
		ref: '00701.mpls',
		cls: 'primary',
		name: 'SF_Dont',
		secs: 917,
		bytes: 3622416384,
		excluded: false,
		category: 'extra'
	},
	{
		index: 216,
		ref: '00702.mpls',
		cls: 'primary',
		name: 'SF_Calling',
		secs: 718,
		bytes: 2837256192,
		excluded: false,
		category: 'extra'
	},
	{
		index: 217,
		ref: '00703.mpls',
		cls: 'primary',
		name: 'SF_Destiny',
		secs: 380,
		bytes: 1501310976,
		excluded: false,
		category: 'extra'
	},
	{
		index: 218,
		ref: '00704.mpls',
		cls: 'primary',
		name: 'SF_Assassins',
		secs: 319,
		bytes: 1259433984,
		excluded: false,
		category: 'extra'
	},
	{
		index: 219,
		ref: '00705.mpls',
		cls: 'primary',
		name: 'SF_Red',
		secs: 387,
		bytes: 1525641216,
		excluded: false,
		category: 'extra'
	},
	{
		index: 220,
		ref: '00706.mpls',
		cls: 'primary',
		name: 'SF_NYC',
		secs: 360,
		bytes: 1422839808,
		excluded: false,
		category: 'extra'
	},
	{
		index: 221,
		ref: '00707.mpls',
		cls: 'primary',
		name: 'SF_Trailer',
		secs: 153,
		bytes: 364836864,
		excluded: false,
		category: 'extra'
	},
	{
		index: 222,
		ref: '00709.mpls',
		cls: 'repeat',
		of: '00451.mpls',
		secs: 120,
		bytes: 285444096,
		excluded: true,
		unrippable: true,
		category: 'extra'
	},
	{
		index: 223,
		ref: '00710.mpls',
		cls: 'primary',
		name: 'SEG Trailer 4',
		secs: 154,
		bytes: 366458880,
		excluded: false,
		category: 'extra'
	},
	{
		index: 254,
		ref: '00812.mpls',
		cls: 'duplicate',
		of: FILM,
		secs: 6073,
		bytes: FILM_BYTES,
		excluded: true,
		unrippable: true,
		category: 'main'
	}
];

function track(s: Spec): TrackView {
	return {
		id: `trk_${s.index}`,
		job_id: 'job_john_wick',
		kind: 'video_title',
		index: s.index,
		source_ref: s.ref,
		status: 'queued',
		output_path: null,
		size_bytes: null,
		expected_size_bytes: s.bytes,
		duration_seconds: null,
		expected_duration_seconds: s.secs,
		attempts: 0,
		last_error: null,
		playlist_name: s.name ?? null,
		source_file: s.ref,
		title_class: s.cls,
		title_class_ref: s.of ?? null,
		title_class_reason: s.reason ?? null,
		category: s.category,
		excluded: s.excluded,
		unrippable: s.unrippable ?? false
	};
}

/** The John Wick Blu-ray: 314 titles, 298 of them excluded decoy playlists of the film (#1). */
export function johnWickTracks(): TrackView[] {
	const listed = new Map(LISTED.map((s) => [s.index, s]));
	const rows: Spec[] = [];
	for (let index = 0; index <= 313; index++) {
		rows.push(
			listed.get(index) ?? {
				index,
				ref: `${String(1000 + index).padStart(5, '0')}.mpls`,
				cls: 'decoy',
				of: FILM,
				secs: 6073,
				bytes: FILM_BYTES,
				excluded: true,
				category: 'main'
			}
		);
	}
	return rows.map(track);
}
