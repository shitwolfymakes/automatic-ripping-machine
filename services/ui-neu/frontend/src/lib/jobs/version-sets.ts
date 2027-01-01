// Version sets on the review card: a title the disc holds more than once (another angle, a copy
// without chapters, a 2D/3D twin, a copy plus a short extra). The pick and the alternates that
// point at it are one set; the card shows the set as one choice. Pure: components render these.
import type { TrackEditRequest, TrackView } from '$lib/types/api.gen';
import { formatBytes, formatMinSec } from '$lib/utils/format';
import type { DecoyGroup } from './title-class';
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
		const found = members.map((m) => memberOf(m, ALTERNATE_KINDS[m.titleClass as string]));
		sets.set(ref, { versionSet: true, pickRef: ref, sourceRef: ref, members: [memberOf(pick, 'pick'), ...found] });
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

// The kinds a view or an angle choice can land on; a subset or a variant is a version of its own.
const GRID_KINDS = new Set<VersionKind>(['pick', 'angle', 'view']);
// Two titles whose lengths are this close are one cut of the film; a length that is not known counts as close.
const SAME_CUT_SECONDS = 2;

function isSameCut(a: VersionMember, b: VersionMember): boolean {
	const [x, y] = [a.row.durationSeconds, b.row.durationSeconds];
	return x == null || y == null || Math.abs(x - y) <= SAME_CUT_SECONDS;
}

/**
 * The members a view or an angle choice can land on: the pick, and the angles and views that run as long as it
 * does. An angle or a 2D twin of another cut of the film points at the pick too, and is a version of its own.
 */
function gridMembers(set: VersionSet): VersionMember[] {
	const pick = set.members[0];
	return set.members.filter((m) => GRID_KINDS.has(m.kind) && isSameCut(m, pick));
}

/** The members no view or angle choice lands on: a copy without chapters, a longer cut, an angle of either. */
export function otherMembers(set: VersionSet): VersionMember[] {
	const grid = new Set(gridMembers(set));
	return set.members.filter((m) => !grid.has(m));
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

/** The words for `n` versions of one sort: none for 0, `one` for 1, else the number before `many`. */
function counted(n: number, one: string, many: string): string[] {
	if (n === 0) return [];
	return [n === 1 ? one : `${n} ${many}`];
}

/**
 * What "All versions" keeps, built from the set: "Keeps all 6 versions of this film: both views, both angles,
 * the shorter cut and the one with a short extra". The other versions are listed against the main one unless
 * the views or angles already include it. An angle or view of another cut is one of another length.
 */
export function allVersionsLine(set: VersionSet): string {
	const n = set.members.length;
	const head = n === 2 ? 'Keeps both versions of this film' : `Keeps all ${n} versions of this film`;
	const axes: string[] = [];
	const angles = anglesOf(set).length;
	if (new Set(gridMembers(set).map((m) => m.view)).size > 1) axes.push('both views');
	if (angles > 1) axes.push(angles === 2 ? 'both angles' : `all ${angles} angles`);
	const otherCuts = otherMembers(set).filter((m) => GRID_KINDS.has(m.kind)).length;
	const others = [
		...counted(countOf(set, 'subset'), 'the shorter cut', 'shorter cuts'),
		...counted(countOf(set, 'variant'), 'the one with a short extra', 'with a short extra'),
		...counted(otherCuts, 'one of another length', 'of another length')
	];
	const parts = axes.length > 0 || others.length === 0 ? [...axes, ...others] : ['the main version', ...others];
	return parts.length ? `${head}: ${listed(parts)}` : head;
}

/** The size of every member together, ~ when any is a scan estimate (`trackSizeBytes`); null when none is known. */
export function allVersionsSize(
	set: VersionSet,
	tracks: readonly Pick<TrackView, 'id' | 'size_bytes' | 'expected_size_bytes'>[]
): string | null {
	const sizes = set.members
		.map((member) => tracks.find((t) => t.id === member.row.trackId))
		.map((track) => (track ? trackSizeBytes(track) : null))
		.filter((size) => size !== null);
	if (sizes.length === 0) return null;
	const total = sizes.reduce((sum, size) => sum + size.bytes, 0);
	return `${sizes.some((size) => size.estimated) ? '~' : ''}${formatBytes(total)}`;
}

/** The members by number: "#3, #4, #5". */
export function memberNumbers(set: VersionSet): string {
	return set.members.map((m) => `#${m.row.index}`).join(', ');
}

/** The ids "All versions" unticks to in checkbox mode: the main version alone. */
export function mainOnly(set: VersionSet): string[] {
	return [set.members[0].row.trackId as string];
}

/** How the panel shows the set: radios for one choice, checkboxes for several, and whose name it offers. */
export interface ChoiceMode {
	ticked: VersionMember[];
	/** Every member ticked: the "All versions" pick, which stands in single mode too. */
	allTicked: boolean;
	/** Checkboxes: asked for, or two or more ticked short of all. */
	multi: boolean;
	/** The one member kept in single mode, whose edition the panel offers; null with none, several or all. */
	soleKept: VersionMember | null;
}

export function choiceMode(set: VersionSet, multiOn: boolean): ChoiceMode {
	const ticked = tickedMembers(set);
	const allTicked = ticked.length === set.members.length;
	const multi = multiOn || (ticked.length > 1 && !allTicked);
	return { ticked, allTicked, multi, soleKept: !multi && !allTicked ? (ticked[0] ?? null) : null };
}

/**
 * The ids that stay ticked when "Keep more than one" goes off with several kept (`keptIds`, the choice as last
 * saved): the first kept member (the anchor the panel shows) that is not `locked`, so the fold never ticks a
 * version the user did not, nor one that cannot change. Every kept member locked leaves the ticks as they are;
 * none kept folds to none.
 */
export function foldedChoice(
	set: VersionSet,
	keptIds: readonly string[],
	locked: (member: VersionMember) => boolean
): string[] {
	const kept = set.members.filter((m) => keptIds.includes(m.row.trackId as string));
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
