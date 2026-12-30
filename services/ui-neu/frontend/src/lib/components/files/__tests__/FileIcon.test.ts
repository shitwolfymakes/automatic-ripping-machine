import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, cleanup } from '$lib/testing/render';
import FileIcon from '../FileIcon.svelte';

describe('FileIcon', () => {
	afterEach(() => cleanup());

	it.each([
		['directory', 'folder', 'file-icon-directory'],
		['video', 'file-video', 'file-icon-video'],
		['audio', 'file-audio', 'file-icon-audio'],
		['image', 'file-image', 'file-icon-image'],
		['text', 'file-text', 'file-icon-text'],
		['archive', 'file-archive', 'file-icon-archive'],
		['something_else', 'file', 'file-icon-other'],
		['', 'file', 'file-icon-other']
	])('draws %s as the %s icon in the %s colour', (category, icon, colorClass) => {
		const { container } = renderComponent(FileIcon, { props: { category } });
		const svg = container.querySelector('svg');
		expect(svg).toHaveAttribute('data-icon', icon);
		expect(svg).toHaveClass(colorClass, 'h-5', 'w-5');
	});
});
