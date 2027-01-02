<script lang="ts">
	// A check result as a round dot in the status colour with a black mark on
	// it (the design boards' chips and drive strips): 14px in a chip, 16px as
	// `md` in the drive card's status strip. Busy is a plain dot with a
	// small black centre and no glyph.
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import { MARK_GLYPH, type MarkResult } from '$lib/ui/status-mark';

	interface Props {
		result: MarkResult;
		size?: 'sm' | 'md';
		/** An accessible name when the mark carries the meaning; beside text it is decorative. */
		label?: string;
	}

	let { result, size = 'sm', label }: Props = $props();
</script>

<span
	class="status-mark"
	data-result={result}
	data-size={size}
	role={label ? 'img' : undefined}
	aria-label={label}
	aria-hidden={label ? undefined : 'true'}
>
	{#if result !== 'busy'}<Glyph name={MARK_GLYPH[result]} filled class="status-mark-glyph h-full w-full" />{/if}
</span>

<style>
	.status-mark {
		display: inline-flex;
		flex: none;
		align-items: center;
		justify-content: center;
		width: 0.875rem;
		height: 0.875rem;
		border-radius: 9999px;
		color: var(--color-on-frame-accent);
	}
	.status-mark[data-size='md'] {
		width: 1rem;
		height: 1rem;
	}
	/* The dots use the --color-status-* scale, as status-dot does: the tone
	   tokens are muted for text on soft fills and read wrong on a 14px dot. */
	.status-mark[data-result='pass'] {
		background: var(--color-status-success);
	}
	.status-mark[data-result='fail'] {
		background: var(--color-status-error);
	}
	.status-mark[data-result='caution'] {
		background: var(--color-status-waiting);
	}
	.status-mark[data-result='busy'] {
		background: var(--color-status-ripping);
	}
	.status-mark[data-result='busy']::after {
		content: '';
		width: 37.5%;
		height: 37.5%;
		border-radius: 9999px;
		background: currentColor;
	}
	/* The mark is thickened with a same-colour stroke so it holds at 14px: 50
	   units on Material's 960 grid is about 0.75px at that size. */
	/* :global: the class lands on the svg element Glyph renders, a child component's markup, not an element in this template. */
	.status-mark :global(.status-mark-glyph) {
		stroke: currentColor;
		stroke-width: 50;
		stroke-linejoin: round;
	}
</style>
