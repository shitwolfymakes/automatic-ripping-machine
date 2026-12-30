import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import RowChips from '../RowChips.svelte';
import type { RowChip } from '$lib/jobs/review-rows';

afterEach(cleanup);

const chips: RowChip[] = [
	{ testid: 'track-3d', text: '3D', tone: 'info' },
	{ testid: 'track-unrippable', text: 'Not listed', tone: 'warning' }
];

describe('RowChips', () => {
	it('draws each chip with its tone', () => {
		renderComponent(RowChips, { props: { chips } });
		expect(screen.getByTestId('track-3d')).toHaveClass('chip', 'chip-sm', 'chip-info');
		expect(screen.getByTestId('track-unrippable')).toHaveClass('chip', 'chip-sm', 'chip-warning');
		expect(screen.getByTestId('track-unrippable')).toHaveTextContent('Not listed');
	});

	it('draws badges when asked', () => {
		renderComponent(RowChips, { props: { chips, kind: 'badge' } });
		expect(screen.getByTestId('track-3d')).toHaveClass('badge', 'badge-sm', 'badge-info');
		expect(screen.getByTestId('track-unrippable')).toHaveClass('badge-warning');
	});
});
