/** Where a title sits in its series; null where it has no season or no episode. */
export interface EpisodePlace {
	season: number | null;
	episode: number | null;
}

/** Nulls last: a title with no episode follows the placed ones, and a seasonless episode the seasons. */
const rank = (n: number | null) => n ?? Number.MAX_SAFE_INTEGER;

/** The items by season and episode. Those with no episode come last; ties keep the order given. */
export function inEpisodeOrder<T>(items: readonly T[], placeOf: (item: T) => EpisodePlace): T[] {
	const placed = items.filter((i) => placeOf(i).episode != null);
	const unplaced = items.filter((i) => placeOf(i).episode == null);
	placed.sort((x, y) => {
		const [a, b] = [placeOf(x), placeOf(y)];
		return rank(a.season) - rank(b.season) || rank(a.episode) - rank(b.episode);
	});
	return [...placed, ...unplaced];
}
