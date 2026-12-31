<script lang="ts">
	import type { EpisodeStatus } from '$lib/episodes/status';
	import { episodeMatchingDetail } from '$lib/jobs/review-card';
	import Glyph from '$lib/components/shared/Glyph.svelte';

	interface Props {
		/** How the TV job's episode matching stands. */
		status: EpisodeStatus;
		/** Called by the row's links: opens episode matching. */
		onopen: () => void;
	}

	let { status, onopen }: Props = $props();
</script>

<div class="disc-review-widget-row">
	<dt>Episodes</dt>
	<dd data-testid="episode-status" data-state={status.state}>
		{#if status.state === 'matched'}
			<button type="button" class="disc-review-widget-link" onclick={onopen}
				>Episodes matched{status.source ? ` from ${status.source}` : ''}</button
			>
		{:else if status.state === 'guess'}
			<span class="disc-review-widget-attention inline-flex items-center gap-1.5"
				><Glyph name="warning" filled class="h-4 w-4" />Episodes placed, a guess</span
			><span class="disc-review-widget-muted">,</span>
			<button type="button" class="disc-review-widget-link" onclick={onopen}>Review</button>
		{:else if status.state === 'attention'}
			<span class="disc-review-widget-attention">Episodes need attention</span
			>{#if status.unmatched && status.total}<span class="disc-review-widget-muted"
					>, {status.unmatched} of {status.total} titles unmatched</span
				>{/if}<span class="disc-review-widget-muted">,</span>
			<button type="button" class="disc-review-widget-link" onclick={onopen}>Review</button>
		{:else if status.state === 'matching'}
			{@const matchingDetail = episodeMatchingDetail(status)}
			<span class="disc-review-widget-matching">Matching episodes...</span>
			{#if matchingDetail}<span class="disc-review-widget-muted">{matchingDetail}</span>{/if}
		{:else}
			<span class="disc-review-widget-muted">Waiting for show</span>
		{/if}
	</dd>
</div>
