<script lang="ts">
	import Alert from '$lib/components/shared/Alert.svelte';
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import { features } from '$lib/features';
	import { formatBytes } from '$lib/utils/format';
	import type { OrphanFolders } from '$lib/stores/orphan-folders.svelte';

	interface Props {
		orphans: OrphanFolders;
	}

	let { orphans }: Props = $props();
</script>

<!-- Orphan folders modal -->
{#if features.maintenance && orphans.isOpen}
	<div class="modal">
		<button
			type="button"
			class="files-page-modal-backdrop"
			aria-label="Close dialog"
			onclick={() => (orphans.isOpen = false)}
		></button>
		<div class="modal-panel files-page-dialog-panel">
			<!-- Header -->
			<div class="shrink-0 files-page-modal-header">
				<h3 class="modal-title">Orphan Folders</h3>
				<p class="files-page-modal-subtitle">Folders not associated with any job</p>
			</div>

			<!-- Feedback -->
			{#if orphans.feedback}
				<div class="shrink-0 files-page-modal-feedback-row">
					<Alert tone={orphans.feedback.type === 'success' ? 'success' : 'danger'} class="files-page-orphan-feedback">
						{orphans.feedback.message}
					</Alert>
				</div>
			{/if}

			<!-- Content (scrollable) -->
			<div class="min-h-0 flex-1 overflow-y-auto">
				{#if orphans.loading}
					<div class="flex items-center justify-center p-8">
						<Glyph name="loader" class="mr-2 h-5 w-5 files-page-spinner" />
						<span class="files-page-loading-text">Loading...</span>
					</div>
				{:else if orphans.data && orphans.data.folders.length > 0}
					{#each orphans.data.folders as folder (folder.path)}
						<div class="list-row files-page-orphan-row">
							<input
								type="checkbox"
								checked={orphans.selected.has(folder.path)}
								onchange={() => orphans.toggle(folder.path)}
								disabled={orphans.busy}
								class="files-page-select-all"
							/>
							<Glyph name="folder" class="h-5 w-5 shrink-0 files-page-folder-icon" />
							<div class="min-w-0 flex-1">
								<div class="truncate files-page-orphan-name">{folder.name}</div>
								<div class="files-page-orphan-size">{formatBytes(folder.size_bytes)}</div>
							</div>
							<span class="badge files-page-category-badge" data-category={folder.category}>
								{folder.category}
							</span>
							<button
								type="button"
								onclick={() => orphans.deleteOne(folder.path)}
								disabled={orphans.busy}
								class="btn btn-icon files-page-orphan-delete"
								title="Delete folder"
							>
								<Glyph name="trash" class="h-4 w-4" />
							</button>
						</div>
					{/each}
				{:else if orphans.data}
					<div class="files-page-empty">No orphan folders found</div>
				{:else}
					<div class="files-page-empty files-page-empty-error">Failed to load orphan folders</div>
				{/if}
			</div>

			<!-- Footer -->
			<div class="shrink-0 files-page-modal-footer">
				<div class="flex items-center justify-between">
					<div>
						{#if orphans.selected.size > 0}
							<button
								type="button"
								onclick={orphans.deleteSelected}
								disabled={orphans.busy}
								class="btn files-page-bulk-btn files-page-bulk-btn-danger"
							>
								<Glyph name="trash" class="h-4 w-4" />
								Delete {orphans.selected.size} selected
							</button>
						{/if}
					</div>
					<button type="button" onclick={() => (orphans.isOpen = false)} class="btn"> Close </button>
				</div>
			</div>
		</div>
	</div>
{/if}

<style>
	/* :global: set on Alert through its class prop */
	:global(.files-page-orphan-feedback) {
		padding: 0.375rem 0.75rem;
	}
	/* bulk-action buttons are text-xs (0.75rem/1rem) with 0.375rem/0.75rem padding, smaller than
	   .btn's own default 1rem/0.5rem/text-sm - restated here; the icon+label gap is close enough to
	   .btn's own 0.375rem default that no override is needed there */
	.files-page-bulk-btn {
		padding: 0.375rem 0.75rem;
		font-size: 0.75rem;
		line-height: 1rem;
	}
	.files-page-bulk-btn-danger:not(:disabled) {
		border: 0;
		background: var(--color-danger);
		color: var(--color-on-danger);
	}
	/* darkens on hover;
	   no darker danger token exists, so filter substitutes for a literal
	   colour (the lint bans raw colour keywords, even inside color-mix) */
	.files-page-bulk-btn-danger:not(:disabled):hover {
		filter: brightness(0.9);
	}
	/* :global: set on Glyph through its class prop */
	:global(.files-page-folder-icon) {
		color: var(--color-warning-text);
	}
	.files-page-empty {
		padding: 2rem;
		text-align: center;
		font-size: 0.875rem;
		line-height: 1.25rem;
		color: var(--color-text-muted);
	}
	.files-page-select-all {
		height: 1rem;
		width: 1rem;
		border-radius: var(--radius-sm);
		border: 1px solid var(--color-border-field);
		accent-color: var(--color-primary);
	}
	/* .modal is already the fixed, tinted scrim. The close button only fills it
	   to catch clicks: it must not take .modal-backdrop (fixed, z-index 50,
	   tinted), which would cover the panel and swallow every click in it. */
	.files-page-modal-backdrop {
		position: absolute;
		inset: 0;
		z-index: 0;
	}
	.files-page-dialog-panel {
		position: relative;
		z-index: 1;
		display: flex;
		width: 100%;
		max-width: 32rem;
		max-height: 80vh;
		flex-direction: column;
		padding: 0;
	}
	.files-page-modal-header {
		border-bottom: 1px solid var(--color-border);
		padding: 1rem 1.5rem;
	}
	.files-page-modal-subtitle {
		margin-top: 0.25rem;
		font-size: 0.875rem;
		line-height: 1.25rem;
		color: var(--color-text-muted);
	}
	.files-page-modal-feedback-row {
		border-bottom: 1px solid var(--color-border);
		padding: 0.5rem 1.5rem;
	}
	/* :global: the class lands on the svg element Glyph renders, a child component's markup, not an element in this template. */
	:global(.files-page-spinner) {
		color: var(--color-text-faint);
	}
	.files-page-loading-text {
		font-size: 0.875rem;
		line-height: 1.25rem;
		color: var(--color-text-muted);
	}
	/* the row is a plain flex row (no hover/pointer affordance -
	   only its checkbox/delete button are interactive); list-row's own
	   cursor:pointer/hover-tint are for a clickable row and don't apply here */
	.files-page-orphan-row {
		grid-template-columns: auto auto 1fr auto auto;
		gap: 0.75rem;
		padding: 0.625rem 1.5rem;
		cursor: default;
	}
	.files-page-orphan-row:hover {
		background: transparent;
	}
	.files-page-orphan-name {
		font-size: 0.875rem;
		line-height: 1.25rem;
		font-weight: 500;
		color: var(--color-text);
	}
	.files-page-orphan-size {
		font-size: 0.75rem;
		line-height: 1rem;
		color: var(--color-text-muted);
	}
	/* the category pill is a rounded-full badge (px-2 py-0.5 text-xs font-medium) with no shared badge
	   look; nearest
	   tones are warning (raw) and success (completed) */
	.files-page-category-badge {
		border-radius: 9999px;
	}
	.files-page-category-badge[data-category='raw'] {
		background: var(--color-warning-soft);
		color: var(--color-on-warning-soft);
	}
	.files-page-category-badge[data-category='completed'] {
		background: var(--color-success-soft);
		color: var(--color-on-success-soft);
	}
	.files-page-orphan-delete {
		color: var(--color-danger-text);
	}
	.files-page-orphan-delete:hover {
		background: var(--color-danger-soft);
		color: var(--color-danger-text);
	}
	.files-page-modal-footer {
		border-top: 1px solid var(--color-border);
		padding: 1rem 1.5rem;
	}
</style>
