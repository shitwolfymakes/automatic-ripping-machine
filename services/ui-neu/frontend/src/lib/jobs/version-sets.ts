// Version sets on the review card: a title the disc holds more than once (another angle, a copy
// without chapters, a 2D/3D twin, a copy with an extra intro). The pick and the alternates that
// point at it are one set; the card shows the set as one choice. Pure: components render these.
import type { TrackEditRequest, TrackView } from '$lib/types/api.gen';
import { formatBytes, formatMinSec } from '$lib/utils/format';
import type { DecoyGroup } from './title-class';
import type { ReviewRow } from './review-rows';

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
	versionSet: true;
	pickRef: string;
	/** What a decoy group looks for to sit after this set. */
	sourceRef: string;
	/** The pick first, then the alternates in row order. */
	members: VersionMember[];
}

export function isVersionSet<T extends object>(item: T | VersionSet): item is VersionSet {
	return 'versionSet' in item;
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
		versionSet: true,
		pickRef: pick.sourceRef,
		sourceRef: pick.sourceRef,
		members: [memberOf(pick, 'pick'), ...found]
	};
}

function alternatesOf(rows: readonly ReviewRow[]): Map<string, ReviewRow[]> {
	const byPick = new Map<string, ReviewRow[]>();
	for (const row of rows) {
		if (!row.titleClass || !(row.titleClass in ALTERNATE_KINDS) || !row.classRef) continue;
		byPick.set(row.classRef, [...(byPick.get(row.classRef) ?? []), row]);
	}
	return byPick;
}

/**
 * Folds each pick and the alternates that point at it into one set, placed where the pick stood. An
 * alternate whose pick is not among the rows stays an ordinary row; decoy groups pass through.
 */
export function groupVersions(
	items: readonly (ReviewRow | DecoyGroup<ReviewRow>)[]
): (ReviewRow | DecoyGroup<ReviewRow> | VersionSet)[] {
	const rows = items.filter((i): i is ReviewRow => !('decoyGroup' in i));
	const picks = new Map(rows.map((r) => [r.sourceRef, r]));
	const alternates = alternatesOf(rows);
	const folded = new Set<ReviewRow>();
	const sets = new Map<string, VersionSet>();
	for (const [ref, members] of alternates) {
		const pick = picks.get(ref);
		if (!pick) continue;
		members.forEach((m) => folded.add(m));
		sets.set(ref, buildVersionSet(pick, members));
	}
	const out: (ReviewRow | DecoyGroup<ReviewRow> | VersionSet)[] = [];
	for (const item of items) {
		if ('decoyGroup' in item) out.push(item);
		else if (sets.has(item.sourceRef)) out.push(sets.get(item.sourceRef) as VersionSet);
		else if (!folded.has(item)) out.push(item);
	}
	return out;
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
			return withGap('Same film with an extra intro', gap(set, member), 'longer');
		case 'view':
			return `Same film in ${member.view === '3d' ? '3D' : '2D'}`;
	}
}

/** The members whose box is ticked. */
export function tickedMembers(set: VersionSet): VersionMember[] {
	return set.members.filter((m) => !m.row.excluded);
}

/** The disclosure row's text: how many versions, and which ones are kept. */
export function versionSummary(set: VersionSet): string {
	const head = `${set.members.length} versions of the film`;
	const kept = tickedMembers(set);
	if (kept.length === 0) return `${head}: none kept`;
	return `${head}: keeping ${kept.map((m) => `#${m.row.index}`).join(', ')}`;
}

function listed(parts: string[]): string {
	if (parts.length < 2) return parts.join('');
	return `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`;
}

function countOf(set: VersionSet, kind: VersionKind): number {
	return set.members.filter((m) => m.kind === kind).length;
}

/** What "All versions" keeps, built from the set: both views, both angles, the shorter cut, the extra intro. */
export function allVersionsLine(set: VersionSet): string {
	const parts: string[] = [];
	const angles = anglesOf(set).length;
	const subsets = countOf(set, 'subset');
	const variants = countOf(set, 'variant');
	if (new Set(gridMembers(set).map((m) => m.view)).size > 1) parts.push('both views');
	if (angles > 1) parts.push(angles === 2 ? 'both angles' : `all ${angles} angles`);
	if (subsets > 0) parts.push(subsets === 1 ? 'the shorter cut' : `${subsets} shorter cuts`);
	if (variants > 0) parts.push(variants === 1 ? 'the one with the extra intro' : `${variants} with an extra intro`);
	const head = 'Keeps every version of this film';
	return parts.length ? `${head}: ${listed(parts)}` : head;
}

/** The size of every member together; ~ when any is a scan estimate, - when none is known. */
export function allVersionsSize(
	set: VersionSet,
	tracks: readonly Pick<TrackView, 'id' | 'size_bytes' | 'expected_size_bytes'>[]
): string {
	let total = 0;
	let known = false;
	let estimated = false;
	for (const member of set.members) {
		const track = tracks.find((t) => t.id === member.row.trackId);
		const bytes = track?.size_bytes ?? track?.expected_size_bytes;
		if (bytes == null) continue;
		known = true;
		estimated ||= track?.size_bytes == null;
		total += bytes;
	}
	return known ? `${estimated ? '~' : ''}${formatBytes(total)}` : '-';
}

/**
 * The one id that stays ticked when "Keep more than one" goes off with several ticked: the view x angle
 * the ticked grid members stand for (the main view unless only another is ticked, at the lowest ticked
 * angle), else the first ticked other version. Empty when none is ticked.
 */
export function foldedChoice(set: VersionSet): string[] {
	const kept = tickedMembers(set);
	if (kept.length === 0) return [];
	const grid = kept.filter((m) => GRID_KINDS.has(m.kind));
	const only = grid.length > 0 ? chosenOnGrid(set, grid) : kept[0];
	return [only.row.trackId as string];
}

function chosenOnGrid(set: VersionSet, grid: VersionMember[]): VersionMember {
	const main = set.members[0].view;
	const view = grid.some((m) => m.view === main) ? main : grid[0].view;
	const angle = Math.min(...grid.map((m) => m.angle ?? 1));
	return gridMember(set, view, angle) ?? membersInView(set, view)[0];
}

/** One edit list for the whole set: the chosen tracks ticked, every other member unticked. */
export function choiceEdits(set: VersionSet, chosenIds: readonly string[]): TrackEditRequest[] {
	return set.members.map((m) => ({
		track_id: m.row.trackId as string,
		excluded: !chosenIds.includes(m.row.trackId as string)
	}));
}
