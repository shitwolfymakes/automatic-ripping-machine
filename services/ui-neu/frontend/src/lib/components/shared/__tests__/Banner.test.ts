// Open arms the coverage tool reports that are Svelte's, not the component's:
// the class attribute's interpolations compile to `(...) ?? ''`, and tone and
// class are always strings.
import { describe, it, expect, afterEach } from 'vitest';
import { createRawSnippet } from 'svelte';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import Banner from '../Banner.svelte';
import { MATERIAL_PATHS } from '$lib/ui/icons/material-paths.gen';

const snippet = (html: string) => createRawSnippet(() => ({ render: () => html }));

describe('Banner', () => {
	afterEach(cleanup);

	it.each([
		['warning', 'pause-circle'],
		['info', 'play-circle'],
		['danger', 'stop-octagon']
	] as const)('draws the %s banner: a leading block with its 24px icon, then the headline', (tone, icon) => {
		const { container } = renderComponent(Banner, { props: { tone, icon, headline: 'Already ripped' } });
		const banner = container.querySelector('.banner')!;
		expect(banner).toHaveClass('banner', `banner-${tone}`);
		const block = banner.firstElementChild!;
		expect(block).toHaveClass('banner-block');
		const glyph = block.querySelector('svg')!;
		expect(glyph).toHaveAttribute('data-icon', icon);
		expect(glyph).toHaveClass('h-6', 'w-6');
		expect(glyph).toHaveAttribute('aria-hidden', 'true');
		expect(banner.querySelector('.banner-headline')).toHaveTextContent('Already ripped');
	});

	it('draws the icon filled when asked', () => {
		const { container } = renderComponent(Banner, {
			props: { tone: 'warning', icon: 'pause-circle', headline: 'Held', filled: true }
		});
		const { filled, outline } = MATERIAL_PATHS['pause-circle'];
		expect(filled).toBeTruthy();
		expect(filled).not.toBe(outline);
		expect(container.querySelector('path')).toHaveAttribute('d', filled);
	});

	it('puts the detail under the headline and the actions at the trailing edge', () => {
		const { container } = renderComponent(Banner, {
			props: {
				tone: 'warning',
				icon: 'pause-circle',
				headline: 'Already ripped. Rip it again, or abandon?',
				children: snippet('<span>Ripped as Alien.</span>'),
				actions: snippet('<button>Rip again</button>')
			}
		});
		const body = container.querySelector('.banner-body')!;
		expect(body.querySelector('.banner-headline')).toHaveTextContent('Already ripped. Rip it again, or abandon?');
		expect(body.querySelector('.banner-detail')).toHaveTextContent('Ripped as Alien.');
		const actions = container.querySelector('.banner-actions')!;
		expect(actions).toBe(container.querySelector('.banner')!.lastElementChild);
		expect(actions.querySelector('button')).toHaveTextContent('Rip again');
	});

	it('draws no detail box and no action row without content for them', () => {
		const { container } = renderComponent(Banner, {
			props: { tone: 'info', icon: 'clock', headline: 'Awaiting review' }
		});
		expect(container.querySelector('.banner-detail')).toBeNull();
		expect(container.querySelector('.banner-actions')).toBeNull();
	});

	it('sets the aside after the headline text, on the same line', () => {
		const { container } = renderComponent(Banner, {
			props: {
				tone: 'info',
				icon: 'play-circle',
				headline: 'Ready. Ripping starts in',
				aside: snippet('<span data-testid="timer">0m 42s</span>')
			}
		});
		const headline = container.querySelector('.banner-headline')!;
		expect(headline.textContent?.replace(/\s+/g, ' ').trim()).toBe('Ready. Ripping starts in 0m 42s');
		expect(headline.contains(screen.getByTestId('timer'))).toBe(true);
	});

	it('a region is labelled by its headline', () => {
		renderComponent(Banner, {
			props: {
				tone: 'warning',
				icon: 'pause-circle',
				headline: 'Already ripped. Rip it again, or abandon?',
				role: 'region'
			}
		});
		const region = screen.getByRole('region', { name: 'Already ripped. Rip it again, or abandon?' });
		const headline = region.querySelector('.banner-headline')!;
		expect(headline.id).not.toBe('');
		expect(region).toHaveAttribute('aria-labelledby', headline.id);
	});

	it('keeps any other role and live region it is given, unlabelled, and forwards a class', () => {
		const { container } = renderComponent(Banner, {
			props: {
				tone: 'warning',
				icon: 'warning',
				headline: 'Live updates unavailable',
				role: 'status',
				'aria-live': 'polite',
				class: 'shell-live-banner'
			}
		});
		const banner = container.querySelector('.banner')!;
		expect(banner).toHaveAttribute('role', 'status');
		expect(banner).toHaveAttribute('aria-live', 'polite');
		expect(banner).not.toHaveAttribute('aria-labelledby');
		expect(banner).toHaveClass('shell-live-banner');
	});
});
