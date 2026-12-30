import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, cleanup } from '$lib/testing/render';
import { MATERIAL_PATHS } from '$lib/ui/icons/material-paths.gen';
import { MATERIAL_PACK } from '$lib/ui/icons/material-pack';
import { TEST_PACK } from '$lib/ui/icons/__fixtures__/test-pack';
import { schemeIconPack } from '$lib/stores/icon-pack';
import Glyph from '../Glyph.svelte';

function renderSvg(name: string) {
	const { container } = renderComponent(Glyph, { props: { name } });
	return container;
}

describe('Glyph with a scheme pack', () => {
	afterEach(() => {
		cleanup();
		schemeIconPack.set(undefined);
	});

	it('draws a name the scheme pack has from that pack', () => {
		schemeIconPack.set(TEST_PACK);
		expect(renderSvg('check').querySelector('path')).toHaveAttribute('d', 'M1 1');
	});

	it('falls through to the default pack for a name the scheme pack lacks', () => {
		schemeIconPack.set(TEST_PACK);
		expect(renderSvg('bell').querySelector('path')).toHaveAttribute('d', MATERIAL_PATHS.bell.outline);
	});

	it('renders exactly as the default with no scheme pack and with an empty one', () => {
		schemeIconPack.set(undefined);
		const plain = renderSvg('check').innerHTML;
		cleanup();
		schemeIconPack.set({ id: 'empty', style: MATERIAL_PACK.style, icons: {} });
		expect(renderSvg('check').innerHTML).toBe(plain);
	});

	it('redraws when the scheme pack changes', async () => {
		const { container } = renderComponent(Glyph, { props: { name: 'x' } });
		expect(container.querySelector('path')).toHaveAttribute('d', MATERIAL_PATHS.x.outline);
		schemeIconPack.set(TEST_PACK);
		await Promise.resolve();
		expect(container.querySelector('path')).toHaveAttribute('d', 'M2 2');
	});
});
