<script lang="ts">
	// "Load more" under a paged search's results.
	interface Props {
		/** The next page is being fetched. */
		loading: boolean;
		onclick: () => void;
	}

	let { loading, onclick }: Props = $props();
</script>

<button type="button" class="btn btn-ghost btn-sm" {onclick} disabled={loading}>
	{loading ? 'Loading...' : 'Load more'}
</button>
