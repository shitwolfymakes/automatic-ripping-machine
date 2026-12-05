<script lang="ts">
	import TrackProgressRow from '../TrackProgressRow.svelte';
	import type { ComponentProps } from 'svelte';

	let { body = false, ...props }: { body?: boolean } & ComponentProps<typeof TrackProgressRow> = $props();
</script>

<table>
	<tbody>
		{#if body}
			<TrackProgressRow {...props}>
				{#snippet children(label)}
					<div data-testid="custom-body">{@render label()} custom text</div>
				{/snippet}
			</TrackProgressRow>
		{:else}
			<TrackProgressRow {...props} />
		{/if}
	</tbody>
</table>
