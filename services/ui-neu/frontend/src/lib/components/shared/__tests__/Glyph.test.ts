import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, cleanup } from '$lib/testing/render';
import Glyph from '../Glyph.svelte';

function renderSvg(props: Record<string, unknown>) {
	const { container } = renderComponent(Glyph, { props });
	const svg = container.querySelector('svg');
	if (!svg) throw new Error('no svg rendered');
	return svg;
}

describe('Glyph', () => {
	afterEach(() => cleanup());

	it('renders the path for a named glyph', () => {
		const svg = renderSvg({ name: 'check' });
		expect(svg.querySelector('path')).toHaveAttribute('d', 'M5 13l4 4L19 7');
	});

	it('names the icon on the svg', () => {
		expect(renderSvg({ name: 'check' })).toHaveAttribute('data-icon', 'check');
	});

	it("writes the pack's draw style on the svg", () => {
		const svg = renderSvg({ name: 'check' });
		expect(svg).toHaveAttribute('viewBox', '0 0 24 24');
		expect(svg).toHaveAttribute('fill', 'none');
		expect(svg).toHaveAttribute('stroke', 'currentColor');
		expect(svg).toHaveAttribute('stroke-width', '2');
		expect(svg).toHaveAttribute('stroke-linecap', 'round');
		expect(svg).toHaveAttribute('stroke-linejoin', 'round');
	});

	it('applies the default size class plus shrink-0', () => {
		expect(renderSvg({ name: 'check' })).toHaveClass('h-4', 'w-4', 'shrink-0');
	});

	it('appends a custom class alongside the defaults', () => {
		expect(renderSvg({ name: 'check', class: 'mx-auto h-3.5 w-3.5' })).toHaveClass(
			'mx-auto',
			'h-3.5',
			'w-3.5',
			'shrink-0'
		);
	});

	it('drops the default size when the caller sets one', () => {
		const svg = renderSvg({ name: 'check', class: 'h-3 w-3' });
		expect(svg).toHaveClass('h-3');
		expect(svg).not.toHaveClass('h-4');
	});

	it('drops the default size when the caller sets a width alone', () => {
		const svg = renderSvg({ name: 'check', class: 'w-6' });
		expect(svg).toHaveClass('w-6');
		expect(svg).not.toHaveClass('h-4');
		expect(svg).not.toHaveClass('w-4');
	});

	it('is aria-hidden by default with no label', () => {
		const svg = renderSvg({ name: 'check' });
		expect(svg).toHaveAttribute('aria-hidden', 'true');
		expect(svg).not.toHaveAttribute('role');
	});

	it('exposes role="img" and aria-label when label is given', () => {
		const svg = renderSvg({ name: 'check', label: 'Success' });
		expect(svg).toHaveAttribute('role', 'img');
		expect(svg).toHaveAttribute('aria-label', 'Success');
		expect(svg).not.toHaveAttribute('aria-hidden');
	});

	it('renders an empty svg for a name the pack lacks', () => {
		const svg = renderSvg({ name: 'not-a-glyph' });
		expect(svg).toHaveAttribute('data-icon', 'not-a-glyph');
		expect(svg.querySelector('path')).toBeNull();
	});

	it('falls back to the outline when the pack has no filled form', () => {
		const svg = renderSvg({ name: 'check', filled: true });
		expect(svg.querySelector('path')).toHaveAttribute('d', 'M5 13l4 4L19 7');
	});
});
