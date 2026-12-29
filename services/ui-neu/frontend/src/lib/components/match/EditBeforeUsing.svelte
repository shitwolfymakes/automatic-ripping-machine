<script lang="ts">
	// "Edit before using" in the match picker's detail pane: opens the title
	// fields filled from the selected match; while open, they are what Use applies.
	import type { Snippet } from 'svelte';
	import type { ProviderRecordView } from '$lib/types/api.gen';
	import type { TitleEditDraft } from '$lib/stores/title-edit-draft.svelte';
	import TitleEditFields from './TitleEditFields.svelte';

	interface Props {
		draft: TitleEditDraft;
		/** The selected match, details merged in. */
		candidate: ProviderRecordView;
		/** More fields, shown with the title fields. */
		extra?: Snippet;
	}

	let { draft, candidate, extra }: Props = $props();
</script>

<button
	type="button"
	class="edit-before-using-toggle"
	aria-expanded={draft.editing}
	onclick={() => draft.toggle(candidate)}
>
	Edit before using
</button>
{#if draft.editing}
	<TitleEditFields {draft} {extra} />
{/if}

<style>
	.edit-before-using-toggle {
		align-self: flex-start;
		font-size: 0.75rem;
		color: var(--color-primary-text);
		text-decoration: underline;
	}
</style>
