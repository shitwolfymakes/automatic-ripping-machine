<script lang="ts">
	import TitleFamilyLine from '../TitleFamilyLine.svelte';
	import type { ComponentProps } from 'svelte';
	import type { TrackView } from '$lib/types/api.gen';

	let props: Omit<ComponentProps<typeof TitleFamilyLine>, 'head' | 'member'> = $props();
</script>

{#snippet head()}
	<th>#</th>
	<th>Rip</th>
{/snippet}

{#snippet member(track: TrackView)}
	<tr data-testid="caller-member"><td>{track.index}</td></tr>
{/snippet}

<TitleFamilyLine {...props} {head} {member} />
