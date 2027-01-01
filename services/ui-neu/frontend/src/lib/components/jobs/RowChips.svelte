<script lang="ts">
	// The chips that tell a title from its siblings (angle, 3D, not in MakeMKV's list), as the four title
	// tables draw them: chips in the row tables, badges in the film's group table.
	import type { RowChip } from '$lib/jobs/review-rows';

	interface Props {
		chips: RowChip[];
		kind?: 'chip' | 'badge';
	}
	let { chips, kind = 'chip' }: Props = $props();
</script>

{#each chips as chip (chip.testid)}
	<span
		class={kind === 'badge' ? `badge badge-sm badge-${chip.tone}` : `chip chip-sm chip-${chip.tone}`}
		data-testid={chip.testid}>{chip.text}</span
	>
{/each}
