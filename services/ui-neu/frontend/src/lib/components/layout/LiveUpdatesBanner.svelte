<!-- A visible "live updates unavailable" state instead of the WS
     client's silent reconnect loop. Shows only after the connection has
     failed repeatedly (wsStatus 'offline'), stays until a connection
     authenticates, and never renders while the socket is idle or merely
     reconnecting from a blip. -->
<script lang="ts">
	import Banner from '$lib/components/shared/Banner.svelte';
	import { wsStatus } from '$lib/api/ws';
</script>

{#if $wsStatus === 'offline'}
	<Banner
		tone="warning"
		icon="sync-problem"
		headline="Live updates unavailable"
		class="live-updates-banner"
		role="status"
	>
		The live connection to the server keeps failing, so rip progress and events will not refresh until it recovers.
		Reconnecting in the background; pages still load current data when opened. If this persists behind a reverse proxy,
		add its origin to ARM_ALLOWED_ORIGINS.
	</Banner>
{/if}

<style>
	/* :global: set on Banner through its class prop */
	:global(.live-updates-banner) {
		margin-bottom: 1rem;
	}
</style>
