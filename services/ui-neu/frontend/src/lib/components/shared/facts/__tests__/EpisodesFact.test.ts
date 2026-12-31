import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, cleanup, screen } from '$lib/testing/render';
import { MATERIAL_PATHS } from '$lib/ui/icons/material-paths.gen';
import EpisodesFact from '../EpisodesFact.svelte';
import type { EpisodeStatus } from '$lib/episodes/status';

afterEach(cleanup);

function status(state: EpisodeStatus['state']): EpisodeStatus {
	return { state, source: null, total: 4, unmatched: 1 };
}

describe('EpisodesFact', () => {
	it('puts a filled warning mark before "Episodes placed, a guess"', () => {
		renderComponent(EpisodesFact, { props: { status: status('guess'), onopen: () => {} } });
		const attention = screen.getByText('Episodes placed, a guess');
		const icon = attention.querySelector('svg');
		expect(icon).toHaveAttribute('data-icon', 'warning');
		expect(icon).toHaveClass('h-4', 'w-4');
		expect(icon?.querySelector('path')).toHaveAttribute('d', MATERIAL_PATHS.warning.filled);
		expect(attention.firstElementChild).toBe(icon);
		// The svg is display: block under the preflight, so the span must lay it out as a flex row to keep one line.
		expect(attention).toHaveClass('disc-review-widget-attention', 'inline-flex', 'items-center', 'gap-1.5');
	});

	it('draws no mark in the other states', () => {
		for (const state of ['matched', 'attention', 'matching', 'waiting'] as const) {
			renderComponent(EpisodesFact, { props: { status: status(state), onopen: () => {} } });
			expect(document.querySelector('svg')).toBeNull();
			cleanup();
		}
	});
});
