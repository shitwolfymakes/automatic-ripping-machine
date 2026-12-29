<script lang="ts">
	import TrackRipRow from '../TrackRipRow.svelte';
	import type { ComponentProps } from 'svelte';

	let props: ComponentProps<typeof TrackRipRow> = $props();
</script>

<table>
	<tbody>
		<TrackRipRow {...props} />
	</tbody>
</table>
