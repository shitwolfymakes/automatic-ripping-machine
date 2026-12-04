import { describe, it, expect } from 'vitest';
import { pauseBannerText, rippingToggleLabel } from '../ripping-toggle';

describe('pauseBannerText', () => {
	it('reads Hold for review when paused with Review first on', () => {
		expect(pauseBannerText(true)).toEqual({
			title: 'Hold for review',
			body: 'New discs wait for your review before they start ripping.'
		});
	});

	it('reads Ripping Paused when paused with Review first off', () => {
		expect(pauseBannerText(false)).toEqual({
			title: 'Ripping Paused',
			body: "New discs won't start ripping while paused."
		});
	});
});

describe('rippingToggleLabel', () => {
	it('reads Auto-Start while ripping is enabled', () => {
		expect(rippingToggleLabel(true, false)).toBe('Auto-Start');
	});

	it('reads Auto-Start while enabled even with Review first on', () => {
		expect(rippingToggleLabel(true, true)).toBe('Auto-Start');
	});

	it('reads Hold for review when paused with Review first on', () => {
		expect(rippingToggleLabel(false, true)).toBe('Hold for review');
	});

	it('reads Paused when paused with Review first off', () => {
		expect(rippingToggleLabel(false, false)).toBe('Paused');
	});
});
