<script lang="ts">
	// Stands in for ApplySessionDialog: buttons call the card's callbacks.
	let {
		onclose,
		onapplied,
		onopenepisodes
	}: { onclose: () => void; onapplied: () => void; onopenepisodes?: () => void } = $props();
</script>

<div data-testid="apply-session-stub">
	<button type="button" onclick={() => onapplied()}>Stub apply</button>
	<button type="button" onclick={() => onclose()}>Stub close</button>
	{#if onopenepisodes}
		<button
			type="button"
			onclick={() => {
				onclose();
				onopenepisodes();
			}}>Stub open episodes</button
		>
	{/if}
</div>
