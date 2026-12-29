<script lang="ts">
	import type { GpuView } from '$lib/types/api.gen';
	import GpusCard from '../GpusCard.svelte';

	// Holds the card's bound list and loaded flag in real $state, as its
	// parents do, so a test can read back what the card wrote.
	let gpus = $state<GpuView[]>([]);
	let loaded = $state(false);
	const bound = $derived(`${loaded ? 'loaded' : 'loading'}: ${gpus.map((g) => `${g.id}=${g.enabled}`).join(',')}`);
</script>

<GpusCard bind:gpus bind:loaded />
<output data-testid="harness-bound">{bound}</output>
