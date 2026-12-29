<script lang="ts">
	import TitleGroupTable from '../TitleGroupTable.svelte';
	import type { ComponentProps, Snippet } from 'svelte';
	import type { TrackView } from '$lib/types/api.gen';
	import type { RowNote } from '$lib/jobs/title-groups';

	let props: Omit<ComponentProps<typeof TitleGroupTable>, 'head' | 'row' | 'member'> = $props();
</script>

{#snippet head(selectAll: Snippet)}
	<th>#</th>
	<th data-testid="caller-rip-header">Rip {@render selectAll()}</th>
{/snippet}

{#snippet row(track: TrackView, note: RowNote)}
	<tr data-testid="caller-row">
		<td>{track.index}</td>
		<td>
			{note.reason}
			{#if note.chooseAnother}
				<button type="button" onclick={note.chooseAnother}>Pick another</button>
			{/if}
		</td>
	</tr>
{/snippet}

{#snippet member(track: TrackView)}
	<tr data-testid="caller-member"><td>{track.index}</td></tr>
{/snippet}

<TitleGroupTable {...props} {head} {row} {member} />
