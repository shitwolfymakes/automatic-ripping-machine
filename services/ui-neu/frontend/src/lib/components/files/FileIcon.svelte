<script lang="ts">
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import type { IconName } from '$lib/ui/icons/icon-names';

	interface Props {
		category?: string;
	}

	let { category = '' }: Props = $props();

	const ICONS: Record<string, { name: IconName; color: string }> = {
		directory: { name: 'folder', color: 'file-icon-directory' },
		video: { name: 'file-video', color: 'file-icon-video' },
		audio: { name: 'file-audio', color: 'file-icon-audio' },
		image: { name: 'file-image', color: 'file-icon-image' },
		text: { name: 'file-text', color: 'file-icon-text' },
		archive: { name: 'file-archive', color: 'file-icon-archive' },
		other: { name: 'file', color: 'file-icon-other' }
	};

	let icon = $derived(ICONS[category] ?? ICONS.other);
	let classes = $derived(`h-5 w-5 ${icon.color}`);
</script>

<Glyph name={icon.name} class={classes} />

<style>
	/* file-icon-*: category colour, text colour only, so plain colour rules on
	   tokens (no shared block covers a 7-way category palette on a
	   single-purpose icon). :global: the class lands on the svg element Glyph
	   renders, a child component's markup, not an element in this template. */
	/* :global: the class lands on the svg Glyph renders */
	:global(.file-icon-directory) {
		color: var(--color-accent-1);
	}
	/* :global: the class lands on the svg Glyph renders */
	:global(.file-icon-video) {
		color: var(--color-accent-3);
	}
	/* :global: the class lands on the svg Glyph renders */
	:global(.file-icon-audio) {
		color: var(--color-success-text);
	}
	/* :global: the class lands on the svg Glyph renders */
	:global(.file-icon-image) {
		color: var(--color-accent-2);
	}
	/* :global: the class lands on the svg Glyph renders */
	:global(.file-icon-text) {
		color: var(--color-text-muted);
	}
	/* :global: the class lands on the svg Glyph renders */
	:global(.file-icon-archive) {
		color: var(--color-warning-text);
	}
	/* :global: the class lands on the svg Glyph renders */
	:global(.file-icon-other) {
		color: var(--color-text-faint);
	}
</style>
