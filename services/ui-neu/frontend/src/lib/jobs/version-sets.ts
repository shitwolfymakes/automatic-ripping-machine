// Version sets on the review card: a title the disc holds more than once (another angle, a copy
// without chapters, a 2D/3D twin, a copy plus a short extra). The pick and the alternates that
// point at it are one set; the card shows the set as one choice. Pure: components render these.
import type { TrackEditRequest, TrackView } from '$lib/types/api.gen';
import { formatBytes, formatMinSec } from '$lib/utils/format';
import type { ReviewRow } from './review-rows';
import { trackSizeBytes } from './track-fields';

/** A title ref `00334.mpls` or `00334.mpls:2` (angle 2) split in two; null for a ref that is neither. */
export function parseTitleRef(ref: string): { source: string; angle: number | null } | null {
	const [source, angle, ...rest] = ref.split(':');
	if (!source || rest.length > 0) return null;
	if (angle === undefined) return { source, angle: null };
	if (!/^\d+$/.test(angle) || Number(angle) < 1) return null;
	return { source, angle: Number(angle) };
}

export type View = '2d' | '3d';
export type VersionKind = 'pick' | 'angle' | 'subset' | 'variant' | 'view';

export interface VersionMember {
	row: ReviewRow;
	kind: VersionKind;
	view: View;
	/** The angle the ref names, null for a playlist without angles. */
	angle: number | null;
}

export interface VersionSet {
	pickRef: string;
	/** The pick first, then the alternates in row order. */
	members: VersionMember[];
}

const ALTERNATE_KINDS: Record<string, VersionKind> = {
	angle: 'angle',
	subset: 'subset',
	variant: 'variant',
	view: 'view'
};

function memberOf(row: ReviewRow, kind: VersionKind): VersionMember {
	return { row, kind, view: row.stereo3d ? '3d' : '2d', angle: row.angle };
}

/** Whether a class names a version of another title (an angle, a shorter cut, an extra intro, a 2D/3D twin). */
export function isAlternateClass(titleClass: string | null | undefined): boolean {
	return !!titleClass && titleClass in ALTERNATE_KINDS;
}

/** One set from a pick and the alternates that point at it, the alternates in the order given. */
export function buildVersionSet(pick: ReviewRow, alternates: readonly ReviewRow[]): VersionSet {
	const found = alternates.map((m) => memberOf(m, ALTERNATE_KINDS[m.titleClass as string]));
	return {
		pickRef: pick.sourceRef,
		members: [memberOf(pick, 'pick'), ...found]
	};
}

/** Whether the disc holds a film more than once: an alternate title points at a title that is listed. */
export function hasVersionSets(
	tracks: readonly Pick<TrackView, 'source_ref' | 'title_class' | 'title_class_ref'>[]
): boolean {
	const refs = new Set(tracks.map((t) => t.source_ref));
	return tracks.some(
		(t) => !!t.title_class && t.title_class in ALTERNATE_KINDS && !!t.title_class_ref && refs.has(t.title_class_ref)
	);
}

// The members a view or an angle choice can land on; a subset or a variant is a version of its own.
const GRID_KINDS = new Set<VersionKind>(['pick', 'angle', 'view']);

function gridMembers(set: VersionSet): VersionMember[] {
	return set.members.filter((m) => GRID_KINDS.has(m.kind));
}

/** The members that are neither an angle nor a view of the pick: a copy without chapters, a longer cut. */
export function otherMembers(set: VersionSet): VersionMember[] {
	return set.members.filter((m) => !GRID_KINDS.has(m.kind));
}

/** One radio of a view or angle choice: the value it names and the member it lands on. */
export interface AxisChoice<T> {
	value: T;
	target: VersionMember;
}

/** The grid members of a view, by angle; a playlist without angles stands as angle 1. */
function membersInView(set: VersionSet, view: View): VersionMember[] {
	return gridMembers(set)
		.filter((m) => m.view === view)
		.sort((a, b) => (a.angle ?? 1) - (b.angle ?? 1));
}

/**
 * The view choice from the anchor: each view the set offers, in the order it first appears, and the
 * member it lands on. The view and the angle are independent: a new view keeps the anchor's angle
 * when it has it, else takes its first angle.
 */
export function viewChoices(set: VersionSet, anchor: VersionMember): AxisChoice<View>[] {
	const angle = anchor.angle ?? 1;
	const views = [...new Set(gridMembers(set).map((m) => m.view))];
	return views.map((view) => {
		const members = membersInView(set, view);
		return { value: view, target: members.find((m) => (m.angle ?? 1) === angle) ?? members[0] };
	});
}

/** Every angle the set offers across its views, ascending; a playlist without angles stands as angle 1. */
export function anglesOf(set: VersionSet): number[] {
	return [...new Set(gridMembers(set).map((m) => m.angle ?? 1))].sort((a, b) => a - b);
}

function gridMember(set: VersionSet, view: View, angle: number): VersionMember | undefined {
	return membersInView(set, view).find((m) => (m.angle ?? 1) === angle);
}

/**
 * The angle choice from the anchor: every angle the set offers, ascending, and the member it lands on.
 * View and angle combine: an angle stays in the anchor's view when it has it, else moves to the first
 * title that has it.
 */
export function angleChoices(set: VersionSet, anchor: VersionMember): AxisChoice<number>[] {
	return anglesOf(set).map((angle) => ({
		value: angle,
		target:
			gridMember(set, anchor.view, angle) ?? (gridMembers(set).find((m) => (m.angle ?? 1) === angle) as VersionMember)
	}));
}

/** The chips of a member: its angle when it names one, and its view when the set mixes views or is 3D. */
export function versionChips(set: VersionSet, member: VersionMember): string[] {
	const chips: string[] = [];
	if (member.angle !== null) chips.push(`Angle ${member.angle}`);
	if (member.view === '3d') chips.push('3D');
	else if (set.members.some((m) => m.view === '3d')) chips.push('2D');
	return chips;
}

function gap(set: VersionSet, member: VersionMember): number {
	const pick = set.members[0].row.durationSeconds;
	const own = member.row.durationSeconds;
	return pick == null || own == null ? 0 : Math.abs(own - pick);
}

function withGap(text: string, seconds: number, word: 'shorter' | 'longer'): string {
	return seconds > 0 ? `${text}, ${formatMinSec(seconds, 1)} ${word}` : text;
}

/** One sentence on how the member differs from the pick. */
export function versionLine(set: VersionSet, member: VersionMember): string {
	switch (member.kind) {
		case 'pick':
			return 'Main version';
		case 'angle':
			return 'Same film, other angle';
		case 'subset':
			return withGap('Same film', gap(set, member), 'shorter');
		case 'variant':
			return withGap('Same film plus a short extra', gap(set, member), 'longer');
		case 'view':
			return `Same film in ${member.view === '3d' ? '3D' : '2D'}`;
	}
}

/** The members whose box is ticked. */
export function tickedMembers(set: VersionSet): VersionMember[] {
	return set.members.filter((m) => !m.row.excluded);
}

function listed(parts: string[]): string {
	if (parts.length < 2) return parts.join('');
	return `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`;
}

function countOf(set: VersionSet, kind: VersionKind): number {
	return set.members.filter((m) => m.kind === kind).length;
}

/**
 * What "All versions" keeps, built from the set: "Keeps all 6 versions of this film: both views, both angles,
 * the shorter cut and the one with a short extra". The other versions are listed against the main one unless
 * the views or angles already include it.
 */
export function allVersionsLine(set: VersionSet): string {
	const n = set.members.length;
	const head = n === 2 ? 'Keeps both versions of this film' : `Keeps all ${n} versions of this film`;
	const axes: string[] = [];
	const angles = anglesOf(set).length;
	if (new Set(gridMembers(set).map((m) => m.view)).size > 1) axes.push('both views');
	if (angles > 1) axes.push(angles === 2 ? 'both angles' : `all ${angles} angles`);
	const others: string[] = [];
	const subsets = countOf(set, 'subset');
	const variants = countOf(set, 'variant');
	if (subsets > 0) others.push(subsets === 1 ? 'the shorter cut' : `${subsets} shorter cuts`);
	if (variants > 0) others.push(variants === 1 ? 'the one with a short extra' : `${variants} with a short extra`);
	const parts = axes.length > 0 || others.length === 0 ? [...axes, ...others] : ['the main version', ...others];
	return parts.length ? `${head}: ${listed(parts)}` : head;
}

/** The pick that keeps every member: "Keep both" for a pair, "Keep all N" for more. */
export function keepAllLabel(set: VersionSet): string {
	return set.members.length === 2 ? 'Keep both' : `Keep all ${set.members.length}`;
}

/**
 * The Keep row's sentence: the pick, the size of every member together (scan estimates included; left
 * out when none is known), and what keeping several means for the files.
 */
export function keepAllLine(
	set: VersionSet,
	tracks: readonly Pick<TrackView, 'id' | 'size_bytes' | 'expected_size_bytes'>[]
): string {
	const sizes = set.members
		.map((member) => tracks.find((t) => t.id === member.row.trackId))
		.map((track) => (track ? trackSizeBytes(track) : null))
		.filter((size) => size !== null);
	const total = sizes.reduce((sum, size) => sum + size.bytes, 0);
	const size = sizes.length > 0 ? `, about ${formatBytes(total)}` : '';
	return `${keepAllLabel(set)}${size}. Each then gets an edition name for its file.`;
}

/**
 * The ids that stay ticked when "Keep more than one" goes off with several ticked: the first ticked member
 * (the anchor the panel shows) that is not `locked`, so the fold never ticks a version the user did not, nor
 * one that cannot change. Every ticked member locked leaves the ticks as they are; none ticked folds to none.
 */
export function foldedChoice(set: VersionSet, locked: (member: VersionMember) => boolean): string[] {
	const kept = tickedMembers(set);
	const free = kept.find((m) => !locked(m));
	return (free ? [free] : kept).map((m) => m.row.trackId as string);
}

/** One edit list for the whole set: the chosen tracks ticked, every other member unticked. */
export function choiceEdits(set: VersionSet, chosenIds: readonly string[]): TrackEditRequest[] {
	return set.members.map((m) => ({
		track_id: m.row.trackId as string,
		excluded: !chosenIds.includes(m.row.trackId as string)
	}));
}
