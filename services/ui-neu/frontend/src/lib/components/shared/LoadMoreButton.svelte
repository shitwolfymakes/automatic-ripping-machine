<script lang="ts">
	// "Load more" under a paged search's results, or a list's "Show all" when `label` says so.
	interface Props {
		/** The next page is being fetched. */
		loading: boolean;
		onclick: () => void;
		label?: string;
	}

	let { loading, onclick, label = 'Load more' }: Props = $props();
</script>

<button type="button" class="btn btn-ghost btn-sm" {onclick} disabled={loading}>
	{loading ? 'Loading...' : label}
</button>
