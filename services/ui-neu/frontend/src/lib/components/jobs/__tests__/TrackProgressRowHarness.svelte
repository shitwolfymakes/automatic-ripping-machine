<script lang="ts">
	import TrackProgressRow from '../TrackProgressRow.svelte';
	import type { ComponentProps } from 'svelte';

	let props: ComponentProps<typeof TrackProgressRow> = $props();
</script>

<table>
	<tbody>
		<TrackProgressRow {...props} />
	</tbody>
</table>
