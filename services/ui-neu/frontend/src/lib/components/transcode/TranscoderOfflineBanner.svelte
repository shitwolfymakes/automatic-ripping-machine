<script lang="ts">
	// The transcoder stats poll failed: a danger banner in place of the stats block.
	import { fade } from 'svelte/transition';
	import Banner from '$lib/components/shared/Banner.svelte';
	import { fadeIn, fadeOut } from '$lib/ui/transitions';
</script>

<div in:fade={fadeIn} out:fade={fadeOut}>
	<Banner tone="danger" icon="cloud-off" headline="Transcoder offline">
		The transcoder service is not responding. Transcoding features are unavailable.
	</Banner>
</div>
