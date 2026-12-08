<script lang="ts">
	// The title fields a match is edited in, or a title is typed by hand: title,
	// year, type and poster, plus any fields the caller adds.
	import type { Snippet } from 'svelte';
	import type { TitleEditDraft } from '$lib/stores/title-edit-draft.svelte';

	interface Props {
		draft: TitleEditDraft;
		/** More fields, laid out in the same grid. */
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
