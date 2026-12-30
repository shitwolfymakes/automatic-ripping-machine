import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, cleanup } from '$lib/testing/render';
import { MATERIAL_PATHS } from '$lib/ui/icons/material-paths.gen';
import StatusMark from '../StatusMark.svelte';

describe('StatusMark', () => {
	afterEach(cleanup);

	it.each([
		['pass', 'check'],
		['fail', 'x'],
		['caution', 'alert-mark']
	] as const)('draws the %s dot with a filled %s at the dot size, hidden from readers', (result, glyph) => {
		const { container } = renderComponent(StatusMark, { props: { result } });
		const mark = container.querySelector('.status-mark')!;
		expect(mark).toHaveAttribute('data-result', result);
		expect(mark).toHaveAttribute('data-size', 'sm');
		expect(mark).toHaveAttribute('aria-hidden', 'true');
		expect(mark).not.toHaveAttribute('role');
		const icon = mark.querySelector('svg')!;
		expect(icon).toHaveAttribute('data-icon', glyph);
		expect(icon).toHaveClass('status-mark-glyph', 'h-full', 'w-full');
		expect(icon.querySelector('path')).toHaveAttribute('d', MATERIAL_PATHS[glyph].filled);
	});

	it('draws the busy dot with no glyph', () => {
		const { container } = renderComponent(StatusMark, { props: { result: 'busy' } });
		const mark = container.querySelector('.status-mark')!;
		expect(mark).toHaveAttribute('data-result', 'busy');
		expect(mark.querySelector('svg')).toBeNull();
	});

	it('takes the md size', () => {
		const { container } = renderComponent(StatusMark, { props: { result: 'pass', size: 'md' } });
		expect(container.querySelector('.status-mark')).toHaveAttribute('data-size', 'md');
	});

	it('is an image with its label when it carries the meaning', () => {
		const { container } = renderComponent(StatusMark, { props: { result: 'fail', label: 'Not writable' } });
		const mark = container.querySelector('.status-mark')!;
		expect(mark).toHaveAttribute('role', 'img');
		expect(mark).toHaveAttribute('aria-label', 'Not writable');
		expect(mark).not.toHaveAttribute('aria-hidden');
	});
});
