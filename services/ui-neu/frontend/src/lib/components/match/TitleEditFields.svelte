<script lang="ts">
	// The title, year, type and poster fields of a TitleEditDraft: "Edit before
	// using" on a match, and the track editor's Manual mode.
	import type { Snippet } from 'svelte';
	import type { TitleEditDraft } from '$lib/stores/title-edit-draft.svelte';

	interface Props {
		draft: TitleEditDraft;
		/** More fields after the poster URL. */
		extra?: Snippet;
	}

	let { draft, extra }: Props = $props();
</script>

<div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
	<label class="field sm:col-span-2">
		<span class="field-label">Title</span>
		<input type="text" bind:value={draft.title} />
	</label>
	<label class="field">
		<span class="field-label">Year</span>
		<input type="text" bind:value={draft.year} />
	</label>
	<label class="field">
		<span class="field-label">Type</span>
		<select bind:value={draft.type}>
			<option value="movie">Movie</option>
			<option value="series">Series</option>
		</select>
	</label>
	<label class="field sm:col-span-2">
		<span class="field-label">Poster URL</span>
		<input
			type="text"
			bind:value={draft.posterUrl}
			oninput={() => (draft.posterEdited = true)}
			placeholder="https://..."
		/>
	</label>
	{@render extra?.()}
</div>
