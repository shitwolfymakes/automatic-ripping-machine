import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import StackedBar from '../StackedBar.svelte';

const SEGMENTS = [
	{ key: 'a', label: 'Alpha', value: 3, color: 'var(--color-accent-1)' },
	{ key: 'b', label: 'Beta', value: 1, color: null }
];

describe('StackedBar', () => {
	afterEach(() => cleanup());

	it('is one image to assistive tech, named by its label', () => {
		renderComponent(StackedBar, { props: { segments: SEGMENTS, label: 'Alpha 3, Beta 1' } });
		expect(screen.getByRole('img')).toHaveAccessibleName('Alpha 3, Beta 1');
	});

	it('sizes each segment by its value and colours it, a null colour leaving the bare track', () => {
		const { container } = renderComponent(StackedBar, { props: { segments: SEGMENTS, label: 'x' } });
		const [a, b] = container.querySelectorAll<HTMLElement>('[data-progress-track] [data-segment]');
		expect(a.style.getPropertyValue('--segment-share')).toBe('3');
		expect(a.style.getPropertyValue('--segment-color')).toBe('var(--color-accent-1)');
		expect(b.style.getPropertyValue('--segment-share')).toBe('1');
		expect(b.style.getPropertyValue('--segment-color')).toBe('');
	});

	it('has a legend entry per segment with its value and a matching swatch', () => {
		const { container } = renderComponent(StackedBar, { props: { segments: SEGMENTS, label: 'x' } });
		const items = screen.getAllByRole('listitem');
		expect(items.map((li) => li.textContent?.trim())).toEqual(['Alpha 3', 'Beta 1']);
		const swatch = container.querySelector<HTMLElement>('li [data-segment="a"]');
		expect(swatch).toHaveAttribute('aria-hidden', 'true');
		expect(swatch?.style.getPropertyValue('--segment-color')).toBe('var(--color-accent-1)');
	});

	it('leaves a zero segment out of the bar, so it takes no gap, and keeps it in the legend', () => {
		const segments = [...SEGMENTS, { key: 'z', label: 'Zero', value: 0, color: 'var(--color-accent-4)' }];
		const { container } = renderComponent(StackedBar, { props: { segments, label: 'x' } });
		const bar = [...container.querySelectorAll<HTMLElement>('[data-progress-track] [data-segment]')];
		expect(bar.map((el) => el.dataset.segment)).toEqual(['a', 'b']);
		expect(screen.getAllByRole('listitem').map((li) => li.textContent?.trim())).toEqual([
			'Alpha 3',
			'Beta 1',
			'Zero 0'
		]);
	});
});
