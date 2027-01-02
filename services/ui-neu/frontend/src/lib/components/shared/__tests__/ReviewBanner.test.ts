import { describe, it, expect, afterEach, vi } from 'vitest';
import { createRawSnippet } from 'svelte';
import { renderComponent, screen, cleanup, within } from '$lib/testing/render';
import ReviewBanner from '../ReviewBanner.svelte';
import type { ReviewBannerSpec } from '$lib/jobs/review-card';

const decision: ReviewBannerSpec = {
	tone: 'warning',
	icon: 'pause-circle',
	filled: true,
	headline: 'Already ripped. Rip it again, or abandon?',
	detail: null,
	actions: ['start', 'abandon'],
	countdown: false
};
const snippet = (html: string) => createRawSnippet(() => ({ render: () => html }));

describe('ReviewBanner', () => {
	afterEach(cleanup);

	it('is a region named by the headline, with the detail children and the actions in keyboard order', () => {
		renderComponent(ReviewBanner, {
			props: {
				spec: decision,
				onabandon: vi.fn(),
				startButtons: snippet('<button type="button">Rip again</button>'),
				children: snippet('<span>Ripped as <a href="/jobs/job_7">Alien</a>.</span>')
			}
		});
		const region = screen.getByRole('region', { name: 'Already ripped. Rip it again, or abandon?' });
		expect(region).toHaveClass('banner', 'banner-warning');
		expect(region.querySelector('svg')).toHaveAttribute('data-icon', 'pause-circle');
		expect(within(region).getByRole('link', { name: 'Alien' })).toBeInTheDocument();
		const focusable = [...region.querySelectorAll('a, button')].map((el) => el.textContent?.trim());
		expect(focusable).toEqual(['Alien', 'Rip again', 'Abandon']);
	});

	it("prints the spec's detail when the caller gives no children", () => {
		renderComponent(ReviewBanner, {
			props: { spec: { ...decision, detail: 'Review the titles now, or let it start on its own.', actions: [] } }
		});
		expect(document.querySelector('.banner-detail')).toHaveTextContent(
			'Review the titles now, or let it start on its own.'
		);
	});

	it('draws no detail and no action row for a bare status', () => {
		renderComponent(ReviewBanner, {
			props: {
				spec: {
					tone: 'info',
					icon: 'clock',
					filled: false,
					headline: 'Awaiting review',
					detail: null,
					actions: [],
					countdown: false
				}
			}
		});
		expect(document.querySelector('.banner-detail')).toBeNull();
		expect(document.querySelector('.banner-actions')).toBeNull();
	});

	it('puts the aside on the headline line', () => {
		renderComponent(ReviewBanner, {
			props: {
				spec: {
					tone: 'info',
					icon: 'play-circle',
					filled: false,
					headline: 'Ready. Ripping starts in',
					detail: null,
					actions: [],
					countdown: true
				},
				aside: snippet('<span data-testid="timer">0m 42s</span>')
			}
		});
		expect(document.querySelector('.banner-headline')!.contains(screen.getByTestId('timer'))).toBe(true);
	});

	it('hands busy to the actions: Use this title is disabled while the accept runs', () => {
		renderComponent(ReviewBanner, {
			props: {
				spec: { ...decision, actions: ['use-match'] },
				onusematch: vi.fn(),
				busy: true
			}
		});
		expect(screen.getByRole('button', { name: 'Use this title' })).toBeDisabled();
	});
});
