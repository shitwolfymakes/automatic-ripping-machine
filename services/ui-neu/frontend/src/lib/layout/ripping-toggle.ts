// Paused with Review first on holds new discs for review (they park instead of
// being refused); paused without it refuses them. The header toggle and the
// dashboard banner name the hold with the same words.
const HOLD_FOR_REVIEW = 'Hold for review';

/** The header toggle's label. */
export function rippingToggleLabel(rippingEnabled: boolean, holdForReview: boolean): string {
	if (rippingEnabled) return 'Auto-Start';
	return holdForReview ? HOLD_FOR_REVIEW : 'Paused';
}

/** The dashboard banner shown while ripping is paused. */
export function pauseBannerText(holdForReview: boolean): { title: string; body: string } {
	if (holdForReview) {
		return { title: HOLD_FOR_REVIEW, body: 'New discs wait for your review before they start ripping.' };
	}
	return { title: 'Ripping Paused', body: "New discs won't start ripping while paused." };
}
