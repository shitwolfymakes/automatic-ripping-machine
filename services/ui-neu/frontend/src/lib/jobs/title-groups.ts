// The review card's three groups: the feature, the extras, and what is not content. A kept title
// carries the titles that hang off it as families (other versions, skipped decoys and copies).
// Pure: components render these.
import type { TrackView } from '$lib/types/api.gen';
import { trackToRow, type RowChip } from './review-rows';
import { refIndexOf, type TitleClassLabel } from './title-class';
import { buildVersionSet, isAlternateClass, type VersionSet } from './version-sets';

export type GroupKey = 'feature' | 'extras' | 'not-content';
export type FamilyKind = 'versions' | 'skipped' | 'copies';

export interface TitleFamily {
	kind: FamilyKind;
	parent: TrackView;
	members: TrackView[];
	/** The parent and its alternates as one set; only on a `versions` family. */
	set?: VersionSet;
}

export interface TitleGroup {
	key: GroupKey;
	kept: TrackView[];
	families: TitleFamily[];
	/** Kept rows and every family member. */
	total: number;
	/** The rows with a ticked box. */
	ripping: number;
}

/** What a title table tells a caller's row about its title, for the caller to show under the name. */
export interface RowNote {
	/** Why the title is kept, or what a not-content title is; null when there is nothing to say. */
	reason: string | null;
	/** Opens the title's skipped family to pick another, or null when it has none. */
	chooseAnother: (() => void) | null;
	/** The fields set by hand, which the group's reset undoes. */
	edits: string[];
	label: TitleClassLabel | null;
	facts: RowChip[];
}

export interface TitleSummary {
	total: number;
	toRip: number;
	toRipBytes: number;
	otherVersions: number;
	decoys: number;
	copies: number;
	notContent: number;
	/** Decoys, copies and not-content rows: the titles left out of the rip. */
	skipped: number;
}

const GROUP_KEYS: GroupKey[] = ['feature', 'extras', 'not-content'];

function isKept(t: TrackView): boolean {
	return !t.title_class || t.title_class === 'primary' || t.title_class === 'edition';
}

function isNotContent(t: TrackView): boolean {
	return t.title_class === 'loop' || t.title_class === 'repeat';
}

function groupOf(t: TrackView): GroupKey {
	if (isNotContent(t)) return 'not-content';
	return t.category === 'main' ? 'feature' : 'extras';
}

function ticked(t: TrackView): boolean {
	return !t.excluded;
}

function familiesFor(
	parent: TrackView,
	rest: readonly TrackView[],
	key: GroupKey,
	refIndex: ReturnType<typeof refIndexOf>
) {
	const mine = rest.filter((t) => t.title_class_ref === parent.source_ref);
	const alternates = mine.filter((t) => isAlternateClass(t.title_class));
	const decoys = mine.filter((t) => t.title_class === 'decoy');
	const copies = mine.filter((t) => t.title_class === 'duplicate');
	const families: TitleFamily[] = [];
	if (alternates.length > 0) {
		const set = buildVersionSet(
			trackToRow(parent, refIndex),
			alternates.map((t) => trackToRow(t, refIndex))
		);
		families.push({ kind: 'versions', parent, members: alternates, set });
	}
	const skipped = key === 'feature' ? [...decoys, ...copies].sort((a, b) => a.index - b.index) : decoys;
	if (skipped.length > 0) families.push({ kind: 'skipped', parent, members: skipped });
	if (key === 'extras' && copies.length > 0) families.push({ kind: 'copies', parent, members: copies });
	return families;
}

/** Sorts a job's titles into the feature, the extras and not content; always the three groups, in that order. */
export function groupTitles(tracks: readonly TrackView[]): TitleGroup[] {
	const refIndex = refIndexOf(tracks);
	const keptRefs = new Set(tracks.filter(isKept).map((t) => t.source_ref));
	// A title whose parent is not on the disc's list stands as a row of its own rather than vanishing.
	const standsAlone = (t: TrackView) => isKept(t) || isNotContent(t) || !keptRefs.has(t.title_class_ref ?? '');
	const rows = tracks.filter(standsAlone);
	const rest = tracks.filter((t) => !standsAlone(t));
	return GROUP_KEYS.map((key) => {
		const heads = rows.filter((t) => groupOf(t) === key);
		const built = key === 'not-content' ? [] : heads.flatMap((t) => familiesFor(t, rest, key, refIndex));
		// A ticked decoy or copy is a deliberate choice, so it sits in the table instead of staying folded.
		// A versions family is left whole: its picker owns which version is kept.
		const folded = (f: TitleFamily, t: TrackView) => f.kind === 'versions' || !ticked(t);
		const lifted = built.flatMap((f) => f.members.filter((t) => !folded(f, t)));
		const families = built
			.map((f) => ({ ...f, members: f.members.filter((t) => folded(f, t)) }))
			.filter((f) => f.members.length > 0);
		const kept = [...heads, ...lifted].sort((a, b) => a.index - b.index);
		const all = [...kept, ...families.flatMap((f) => f.members)];
		return { key, kept, families, total: all.length, ripping: all.filter(ticked).length };
	});
}

/** The element id of a family's line, which a kept row's "Choose another" links to. */
export function familyAnchor(f: Pick<TitleFamily, 'kind' | 'parent'>): string {
	return `title-family-${f.parent.id}-${f.kind}`;
}

/** The families hanging off one kept row, in group order. */
export function familiesOf(groups: readonly TitleGroup[], parent: TrackView): TitleFamily[] {
	return groups.flatMap((g) => g.families.filter((f) => f.parent.id === parent.id));
}

function sizeOf(t: TrackView): number {
	return t.expected_size_bytes ?? t.size_bytes ?? 0;
}

function membersOf(groups: readonly TitleGroup[], kind: FamilyKind): TrackView[] {
	return groups.flatMap((g) => g.families.filter((f) => f.kind === kind).flatMap((f) => f.members));
}

/** The counts and bytes the card's summary line states. */
export function titleSummary(groups: readonly TitleGroup[]): TitleSummary {
	const everyRow = groups.flatMap((g) => [...g.kept, ...g.families.flatMap((f) => f.members)]);
	const picked = everyRow.filter(ticked);
	const skipped = membersOf(groups, 'skipped');
	const copies = [...skipped, ...membersOf(groups, 'copies')].filter((t) => t.title_class === 'duplicate');
	const notContent = groups.find((g) => g.key === 'not-content')?.kept.length ?? 0;
	const decoys = skipped.filter((t) => t.title_class === 'decoy').length;
	return {
		total: everyRow.length,
		toRip: picked.length,
		toRipBytes: picked.reduce((sum, t) => sum + sizeOf(t), 0),
		otherVersions: membersOf(groups, 'versions').length,
		decoys,
		copies: copies.length,
		notContent,
		skipped: decoys + copies.length + notContent
	};
}

export interface RipCounts {
	ripped: number;
	ripping: number;
	/** Ticked titles still queued. */
	waiting: number;
	failed: number;
}

/** How far the rip has got: the titles by their rip status, once the rip has started. */
export function ripCounts(tracks: readonly TrackView[]): RipCounts {
	const count = (match: (t: TrackView) => boolean) => tracks.filter(match).length;
	return {
		ripped: count((t) => t.status === 'done'),
		ripping: count((t) => t.status === 'in_progress'),
		waiting: count((t) => t.status === 'queued' && ticked(t)),
		failed: count((t) => t.status === 'failed')
	};
}
