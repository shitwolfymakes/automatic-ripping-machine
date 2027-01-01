<script lang="ts">
	// The import review of a preset exported from another ARM: what it holds and what differs here.
	import { sharedNotes, sharedRows } from '$lib/handbrake/shared-profile';
	import type { EncoderAvailabilityView, SharedProfileView } from '$lib/types/api.gen';

	interface Props {
		shared: SharedProfileView;
		availability: EncoderAvailabilityView[];
	}

	let { shared, availability }: Props = $props();

	const rows = $derived(sharedRows(shared.profile, availability));
	const notes = $derived(sharedNotes(shared, availability));
</script>

<dl class="shared-rows">
	{#each rows as [label, value] (label)}
		<dt>{label}</dt>
		<dd>{value}</dd>
	{/each}
</dl>
<ul class="shared-notes">
	{#each notes as note, i (i)}<li>{note}</li>{/each}
</ul>

<style>
	.shared-rows {
		display: grid;
		grid-template-columns: max-content 1fr;
		gap: 0.25rem 1rem;
		margin: 0;
	}
	.shared-rows dt {
		color: var(--color-text-secondary);
	}
	.shared-rows dd {
		margin: 0;
		overflow-wrap: anywhere;
	}
	.shared-notes {
		margin: 0;
		padding-left: 1.25rem;
		list-style: disc;
		overflow-wrap: anywhere;
	}
</style>
