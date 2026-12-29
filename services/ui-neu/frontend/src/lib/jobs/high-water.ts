// A percent that never moves backwards within one attempt, shared by every bar that is
// held at its high-water (the staging copy and a track's rip). Pure.

/** The highest percent drawn for a key within one attempt. */
export interface PctHighWater {
	attempts: number;
	pct: number | null;
}

/**
 * The percent to draw: never below the stored high-water within one attempt (a refetch that falls
 * back to a checkpoint must not move the bar back), and a new attempt starts over.
 */
export function shownPct(highWater: PctHighWater | undefined, attempts: number, pct: number | null): PctHighWater {
	if (highWater?.attempts !== attempts || highWater.pct === null) return { attempts, pct };
	return { attempts, pct: pct === null ? highWater.pct : Math.max(highWater.pct, pct) };
}
