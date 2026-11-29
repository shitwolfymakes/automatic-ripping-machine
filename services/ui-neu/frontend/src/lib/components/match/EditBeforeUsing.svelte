<script lang="ts">
	// The detail pane's "Edit before using" link and, while open, its fields.
	import type { Snippet } from 'svelte';
	import type { MetadataCandidate } from '$lib/types/api.gen';
	import type { TitleEditDraft } from '$lib/stores/title-edit-draft.svelte';
	import TitleEditFields from './TitleEditFields.svelte';

	interface Props {
		draft: TitleEditDraft;
		/** The selected match the fields start from. */
		candidate: MetadataCandidate;
		/** More fields after the poster URL. */
		extra?: Snippet;
	}

	let { draft, candidate, extra }: Props = $props();
</script>

<button
	type="button"
	class="title-search-edit-toggle"
	aria-expanded={draft.editing}
	onclick={() => draft.toggle(candidate)}
>
	Edit before using
</button>
{#if draft.editing}
	<TitleEditFields {draft} {extra} />
{/if}

<style>
	.title-search-edit-toggle {
		align-self: flex-start;
		font-size: 0.75rem;
		color: var(--color-primary-text);
		text-decoration: underline;
	}
</style>
