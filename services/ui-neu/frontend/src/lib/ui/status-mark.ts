// A check result's mark: a coloured dot with a black glyph on it, so pass,
// fail and caution differ in shape as well as colour.
import type { IconName } from '$lib/ui/icons/icon-names';

/** What a mark says: pass, fail, caution, or busy (a plain dot with a centre, no glyph). */
export type MarkResult = 'pass' | 'fail' | 'caution' | 'busy';

/** The glyph drawn on each result's dot; busy draws none. */
export const MARK_GLYPH: Record<Exclude<MarkResult, 'busy'>, IconName> = {
	pass: 'check',
	fail: 'x',
	caution: 'alert-mark'
};

/** A yes/no check as a mark. */
export function markResult(ok: boolean): MarkResult {
	return ok ? 'pass' : 'fail';
}

/** The tones a StatusStrip takes. */
export type StripTone = 'ok' | 'busy' | 'danger' | 'warning' | 'muted';

const STRIP_MARK: Record<StripTone, MarkResult | null> = {
	ok: 'pass',
	warning: 'caution',
	danger: 'fail',
	busy: 'busy',
	muted: null
};

/** The mark a marked StatusStrip draws for its tone, or null when the tone has none (muted). */
export function markForTone(tone: StripTone): MarkResult | null {
	return STRIP_MARK[tone];
}
