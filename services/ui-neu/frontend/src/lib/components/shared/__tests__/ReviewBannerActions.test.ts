import { describe, it, expect, afterEach, vi } from 'vitest';
import { createRawSnippet } from 'svelte';
import { renderComponent, screen, cleanup, fireEvent } from '$lib/testing/render';
import ReviewBannerActions from '../ReviewBannerActions.svelte';
import type { ReviewBannerAction } from '$lib/jobs/review-card';

const startButtons = createRawSnippet(() => ({ render: () => '<button type="button">Rip again</button>' }));

function render(actions: ReviewBannerAction[], props: Record<string, unknown> = {}) {
	return renderComponent(ReviewBannerActions, { props: { actions, startButtons, ...props } });
}

describe('ReviewBannerActions', () => {
	afterEach(cleanup);

	it("renders the caller's start buttons for start, then Abandon as a warning button with the ban icon", () => {
		const onabandon = vi.fn();
		render(['start', 'abandon'], { onabandon });
		const buttons = screen.getAllByRole('button');
		expect(buttons.map((b) => b.textContent?.trim())).toEqual(['Rip again', 'Abandon']);
		expect(buttons[1]).toHaveClass('btn', 'btn-warning');
		expect(buttons[1].querySelector('svg')).toHaveAttribute('data-icon', 'ban');
		fireEvent.click(buttons[1]);
		expect(onabandon).toHaveBeenCalledOnce();
	});

	it('renders Use this title, Search and Apply session in the spec order, each calling back', async () => {
		const onusematch = vi.fn();
		const onsearch = vi.fn();
		const onapplysession = vi.fn();
		render(['use-match', 'search', 'apply-session'], { onusematch, onsearch, onapplysession });
		const buttons = screen.getAllByRole('button');
		expect(buttons.map((b) => b.textContent?.trim())).toEqual(['Use this title', 'Search instead', 'Apply session']);
		expect(buttons[0]).toHaveClass('btn-primary');
		expect(buttons[1]).toHaveClass('btn');
		expect(buttons[1]).not.toHaveClass('btn-primary');
		expect(buttons[2]).toHaveClass('btn-primary');
		await fireEvent.click(buttons[0]);
		await fireEvent.click(buttons[1]);
		await fireEvent.click(buttons[2]);
		expect(onusematch).toHaveBeenCalledOnce();
		expect(onsearch).toHaveBeenCalledOnce();
		expect(onapplysession).toHaveBeenCalledOnce();
	});

	it('a Search on its own reads Search and is the primary button', () => {
		render(['search'], { onsearch: vi.fn() });
		expect(screen.getByRole('button')).toHaveTextContent('Search');
		expect(screen.getByRole('button')).not.toHaveTextContent('instead');
		expect(screen.getByRole('button')).toHaveClass('btn-primary');
	});

	it('busy disables Use this title and nothing else', () => {
		render(['use-match', 'search'], { onusematch: vi.fn(), onsearch: vi.fn(), busy: true });
		expect(screen.getByRole('button', { name: 'Use this title' })).toBeDisabled();
		expect(screen.getByRole('button', { name: 'Search instead' })).toBeEnabled();
	});

	it('draws nothing for a start with no start buttons, and no button whose callback is missing', () => {
		const { container } = renderComponent(ReviewBannerActions, {
			props: { actions: ['start', 'abandon', 'use-match', 'search', 'apply-session'] }
		});
		expect(container.querySelector('button')).toBeNull();
	});
});
