<script lang="ts" module>
	// The select-all slot of a caller's header, left empty where a table has no select-all.
	export { noSelectAll };
</script>

<script lang="ts">
	import type { Snippet } from 'svelte';

	interface Props {
		/** The caller's header cells; its argument is the select-all box. */
		head: Snippet<[Snippet]>;
	}

	let { head }: Props = $props();
</script>

{#snippet noSelectAll()}{/snippet}
{@render head(noSelectAll)}
