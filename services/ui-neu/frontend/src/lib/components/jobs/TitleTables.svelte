<script lang="ts">
	// Wraps the title tables (TitleGroupTable, SeriesTitlesTable, TitleFamilyLine and the rows a caller
	// draws in them) and holds the cell and text styles they share, so every page showing them looks alike.
	import type { Snippet } from 'svelte';

	let { children }: { children: Snippet } = $props();
</script>

<div class="title-tables">
	{@render children()}
</div>

<style>
	/* :global: the scroll box sits in TitleGroupTable, SeriesTitlesTable and TitleFamilyLine */
	.title-tables :global(.review-tracks-table-scroll) {
		border: 1px solid var(--color-border);
		border-radius: var(--radius-md);
	}
	/* cell padding is 0.75rem/0.375rem (0.5rem horizontally for the Episode column), between
	   table's own default padding and table-compact's - a custom override
	   rather than either preset */
	/* :global: the tables are drawn by the components this wraps */
	.title-tables :global(.review-tracks-table) {
		font-size: 0.75rem;
		line-height: 1rem;
	}
	/* :global: the tables are drawn by the components this wraps */
	.title-tables :global(.review-tracks-table .table-header) {
		padding: 0.375rem 0.75rem;
	}
	/* :global: the tables are drawn by the components this wraps */
	.title-tables :global(.review-tracks-table .table-cell) {
		padding: 0.375rem 0.75rem;
	}
	/* :global: the search button sits in TitleGroupTable and SeriesTitlesTable rows */
	.title-tables :global(.review-tracks-table-search-btn[aria-pressed='true']) {
		color: var(--color-primary-text);
	}
	/* :global: shared text styles of the wrapped tables */
	.title-tables :global(.review-tracks-table-heading) {
		font-size: 0.875rem;
		line-height: 1.25rem;
		font-weight: 600;
		color: var(--color-text-secondary);
	}
	/* :global: shared text styles of the wrapped tables */
	.title-tables :global(.review-tracks-table-title) {
		font-weight: 500;
		color: var(--color-text-secondary);
	}
	/* :global: shared text styles of the wrapped tables */
	.title-tables :global(.review-tracks-table-faint) {
		color: var(--color-text-faint);
	}
	/* :global: shared text styles of the wrapped tables */
	.title-tables :global(.review-tracks-table-secondary) {
		color: var(--color-text-secondary);
	}
	/* :global: shared text styles of the wrapped tables */
	.title-tables :global(.review-tracks-table-muted) {
		color: var(--color-text-muted);
	}
	/* :global: the empty state of ReviewTracksTable and JobTracksTable */
	.title-tables :global(.review-tracks-table-empty) {
		font-size: 0.875rem;
		line-height: 1.25rem;
		color: var(--color-text-faint);
	}
</style>
