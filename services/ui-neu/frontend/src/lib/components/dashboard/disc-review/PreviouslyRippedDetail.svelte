<script lang="ts">
	// The earlier rip, in one line: "Ripped as [title] on [date]. Its files are
	// still in the library." The decision banner's detail and the dashboard
	// card's notice both read it, so the wording lives here once.
	import type { PreviousRipView } from '$lib/types/api.gen';
	import { formatDateTime } from '$lib/utils/format';

	interface Props {
		/** The earlier rip, or null when the detail has none. */
		previous: PreviousRipView | null;
		/** The card's first detail load is still running: nothing to say yet. */
		loading: boolean;
	}

	let { previous, loading }: Props = $props();

	const FILES: Record<string, string> = {
		true: 'Its files are still in the library.',
		false: 'Some of its files are no longer in the library.'
	};
	let files = $derived(FILES[String(previous?.outputs_present)] ?? 'It has no transcoded files.');
</script>

{#if previous}
	<!-- prettier-ignore -->
	<span>Ripped as <a href="/jobs/{previous.job_id}">{previous.title?.trim() || 'an untitled disc'}</a>{#if previous.ripped_at}&nbsp;on {formatDateTime(previous.ripped_at)}{/if}{previous.status === 'ripped_partial' ? ', partially.' : '.'}</span>
	<span>{files}</span>
{:else if !loading}
	<span>Ripped before, but that job has since been deleted.</span>
{/if}
