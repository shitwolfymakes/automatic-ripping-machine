import { describe, it, expect, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { renderComponent, cleanup } from '$lib/testing/render';
import MediaPill from '../MediaPill.svelte';

const MEDIA = ['movie', 'tv', 'music', 'iso', 'data'] as const;

describe('MediaPill', () => {
	afterEach(cleanup);

	it.each(MEDIA)('names the %s type and marks the pill with data-media', (mediaType) => {
		const { container } = renderComponent(MediaPill, { props: { mediaType } });
		const pill = container.querySelector('.media-pill')!;
		expect(pill).toHaveAttribute('data-media', mediaType);
		expect(pill.textContent?.trim().length).toBeGreaterThan(0);
		expect(pill).toHaveAttribute('title', pill.textContent?.trim());
	});

	it('shows a label in place of the type name while keeping the type colour', () => {
		const { container } = renderComponent(MediaPill, { props: { mediaType: 'tv', label: 'Season 2' } });
		const pill = container.querySelector('.media-pill')!;
		expect(pill).toHaveTextContent('Season 2');
		expect(pill).toHaveAttribute('data-media', 'tv');
	});

	it('colours each type from its tag tokens, with no mode-specific override', () => {
		const source = readFileSync(resolve(__dirname, '../MediaPill.svelte'), 'utf8');
		for (const media of MEDIA) {
			const at = source.indexOf(`[data-media='${media}']`);
			expect(at, media).toBeGreaterThan(-1);
			const rule = source.slice(at).split('}')[0];
			expect(rule, media).toContain(`background: var(--color-tag-${media})`);
			expect(rule, media).toContain(`color: var(--color-on-tag-${media})`);
		}
		// every media type tag carries a 1px edge of its own text at 40%, so a pale tag keeps a boundary
		const edges = source.match(/box-shadow: inset 0 0 0 1px color-mix\(in srgb, currentColor 40%, transparent\);/g);
		expect(edges).toHaveLength(1);
		expect(source).toMatch(/\.media-pill \{[^}]*currentColor 40%/);
		expect(source).not.toContain('.dark');
		expect(source).not.toContain('--color-backdrop');
	});
});
