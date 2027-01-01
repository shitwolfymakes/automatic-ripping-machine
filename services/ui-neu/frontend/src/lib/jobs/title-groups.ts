// The review card's three groups: the feature, the extras, and what is not content. A kept title
// carries the titles that hang off it as families (other versions, skipped decoys and copies).
// Pure: components render these.
import type { TrackView } from '$lib/types/api.gen';
import { trackToRow } from './review-rows';
import { refIndexOf } from './title-class';
import { trackSizeBytes } from './track-fields';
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

/** A decoy nobody has ticked or given an episode: the only title of a series that hangs off another. */
function isLeftoverDecoy(t: TrackView): boolean {
	return t.title_class === 'decoy' && !ticked(t) && t.episode_number == null;
}

/**
 * Sorts a job's titles into the feature, the extras and not content; always the three groups, in that order.
 * On a series (`episodes`) a copy or a version of a title stands as a row of its own, with its tick and its
 * episode fields: two episodes can play the same clips, so either may be an episode. Only a leftover decoy
 * hangs off its title there.
 */
export function groupTitles(
	tracks: readonly TrackView[],
	{ episodes = false }: { episodes?: boolean } = {}
): TitleGroup[] {
	const refIndex = refIndexOf(tracks);
	const keptRefs = new Set(tracks.filter(isKept).map((t) => t.source_ref));
	// A title whose parent is not on the disc's list stands as a row of its own rather than vanishing.
	const standsAlone = (t: TrackView) =>
		isKept(t) || isNotContent(t) || !keptRefs.has(t.title_class_ref ?? '') || (episodes && !isLeftoverDecoy(t));
	const rows = tracks.filter(standsAlone);
	const rest = tracks.filter((t) => !standsAlone(t));
	return GROUP_KEYS.map((key) => {
		const kept = rows.filter((t) => groupOf(t) === key);
		const families = key === 'not-content' ? [] : kept.flatMap((t) => familiesFor(t, rest, key, refIndex));
		const all = [...kept, ...families.flatMap((f) => f.members)];
		return { key, kept, families, total: all.length, ripping: all.filter(ticked).length };
	});
}

/** The element id of a family's line, which a kept row's "Choose another" links to. */
export function familyAnchor(f: Pick<TitleFamily, 'kind' | 'parent'>): string {
	return `title-family-${f.parent.id}-${f.kind}`;
}

/** The families hanging off the kept row with `parentId`, in group order; none for a row with no track. */
export function familiesOf(groups: readonly TitleGroup[], parentId: string | null | undefined): TitleFamily[] {
	return groups.flatMap((g) => g.families.filter((f) => f.parent.id === parentId));
}

/** The bytes a title takes by the shared rule (actual once ripped, else the estimate); 0 when unknown. */
function sizeOf(t: TrackView): number {
	return trackSizeBytes(t)?.bytes ?? 0;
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
	const notContent = groups.filter((g) => g.key === 'not-content').flatMap((g) => g.kept).length;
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
