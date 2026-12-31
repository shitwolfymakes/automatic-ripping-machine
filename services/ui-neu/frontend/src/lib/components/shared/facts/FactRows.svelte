<script lang="ts">
	import type { Snippet } from 'svelte';

	interface Props {
		/** The rows: each a `disc-review-widget-row` div holding a dt and a dd. */
		children: Snippet;
		/** rows: the review card's aligned label column. lines: the job page's lines (job editor design), each row
		 *  its own line with a bold label and its action at the end. */
		variant?: 'rows' | 'lines';
	}

	let { children, variant = 'rows' }: Props = $props();
</script>

<!-- The labelled facts list of the review card and the job page. -->
<dl class="disc-review-widget-rows" data-variant={variant}>
	{@render children()}
</dl>

<style>
	/* One aligned label column for every fact (a single grid, so the labels
	   share a width); each value stays on one line and ellipsizes. The rows
	   come from the components passed in, so the row rules below are :global
	   under this list. */
	.disc-review-widget-rows {
		display: grid;
		grid-template-columns: minmax(4.75rem, max-content) minmax(0, 1fr);
		margin: 0;
		border-top: 1px solid var(--color-border);
		font-size: 0.9375rem;
		line-height: 1.375rem;
	}
	/* :global: rows rendered by the caller and the facts/ components */
	.disc-review-widget-rows :global(.disc-review-widget-row) {
		display: contents;
	}
	/* :global: a row's label and value cells */
	.disc-review-widget-rows :global(.disc-review-widget-row > :is(dt, dd)) {
		margin: 0;
		padding: 0.5625rem 0;
		border-bottom: 1px solid color-mix(in srgb, var(--color-border) 70%, transparent);
	}
	/* :global: a row's label; the gutter is padding, not column-gap, so each divider runs unbroken */
	.disc-review-widget-rows :global(.disc-review-widget-row > dt) {
		align-self: stretch;
		display: flex;
		align-items: center;
		font-size: 0.6875rem;
		font-weight: 700;
		letter-spacing: 0.12em;
		text-transform: uppercase;
		color: var(--color-text-muted);
		padding-right: 1.25rem;
	}
	/* :global: a row's value */
	.disc-review-widget-rows :global(.disc-review-widget-row > dd) {
		display: flex;
		min-width: 0;
		align-items: center;
		gap: 0.375rem;
		overflow: hidden;
		white-space: nowrap;
		color: var(--color-text);
	}
	/* Child component roots (the match explanation, the versions switch) keep their own layout. */
	/* :global: the text parts of a value ellipsize when the row runs out of room */
	.disc-review-widget-rows :global(.disc-review-widget-row > dd > :is(span, a, button)) {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	/* :global: the IMDb pill keeps its size */
	.disc-review-widget-rows :global(.disc-review-widget-row > dd > .badge) {
		flex-shrink: 0;
	}
	/* :global: the muted trailing detail gives way long before the primary value */
	.disc-review-widget-rows :global(.disc-review-widget-row > dd > .disc-review-widget-muted) {
		flex-shrink: 100;
	}
	/* :global: value parts */
	.disc-review-widget-rows :global(.disc-review-widget-muted) {
		color: var(--color-text-muted);
	}
	/* :global: value parts */
	.disc-review-widget-rows :global(.disc-review-widget-source) {
		color: var(--color-text-secondary);
	}
	/* :global: value parts */
	.disc-review-widget-rows :global(.disc-review-widget-ext-id) {
		font-family: var(--font-mono, ui-monospace, monospace);
		font-size: 0.875rem;
		color: var(--color-text-secondary);
	}
	/* :global: value parts */
	.disc-review-widget-rows :global(.disc-review-widget-ext-id:hover) {
		text-decoration: underline;
	}
	/* :global: value parts */
	.disc-review-widget-rows :global(:is(.disc-review-widget-needs, .disc-review-widget-attention)) {
		font-weight: 600;
		color: var(--color-warning-text);
	}
	/* :global: value parts */
	.disc-review-widget-rows :global(.disc-review-widget-matching) {
		font-weight: 600;
		color: var(--color-primary-text);
	}
	/* :global: a link-styled button in a row */
	.disc-review-widget-rows :global(.disc-review-widget-link) {
		padding: 0;
		border: 0;
		background: none;
		font: inherit;
		cursor: pointer;
		color: var(--color-primary-text);
		text-decoration: underline;
	}

	/* The lines variant (job page): a block list, each row a wrapping flex line with a hairline under it. */
	.disc-review-widget-rows[data-variant='lines'] {
		display: block;
	}
	/* :global: rows rendered by the caller and the facts/ components */
	.disc-review-widget-rows[data-variant='lines'] :global(.disc-review-widget-row) {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem 1rem;
		padding: 0.625rem 0;
		border-bottom: 1px solid var(--color-border);
	}
	/* :global: the last row needs no rule under it */
	.disc-review-widget-rows[data-variant='lines'] :global(.disc-review-widget-row:last-child) {
		border-bottom: 0;
	}
	/* :global: the cells draw no rule of their own here */
	.disc-review-widget-rows[data-variant='lines'] :global(.disc-review-widget-row > :is(dt, dd)) {
		padding: 0;
		border-bottom: 0;
	}
	/* :global: a row's label */
	.disc-review-widget-rows[data-variant='lines'] :global(.disc-review-widget-row > dt) {
		flex: 0 0 6.25rem;
		font-size: inherit;
		letter-spacing: normal;
		text-transform: none;
		color: var(--color-text);
	}
	/* :global: a row's value */
	.disc-review-widget-rows[data-variant='lines'] :global(.disc-review-widget-row > dd) {
		flex: 1 1 16rem;
	}
	/* :global: the row's action sits at the end of its line */
	.disc-review-widget-rows[data-variant='lines'] :global(.disc-review-widget-link) {
		margin-left: auto;
	}
</style>
