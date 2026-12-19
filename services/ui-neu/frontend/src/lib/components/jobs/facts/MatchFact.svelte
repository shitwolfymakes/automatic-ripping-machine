<script lang="ts">
	import type { Snippet } from 'svelte';
	import { idLabel, idLink } from '$lib/settings/provider-labels';
	import { CROSS_REFERENCE_ID } from '$lib/jobs/metadata';
	import type { JobMetadata } from '$lib/jobs/metadata';
	import type { JobView } from '$lib/types/api.gen';
	import { isIdentifyMiss, missReason } from '$lib/jobs/review';
	import { isUnmatched } from '$lib/jobs/match';
	import { identifyReportOf } from '$lib/jobs/match-explain';
	import { matchDetailLine, matchProviderLabel } from '$lib/jobs/review-card';
	import MatchWhy from '$lib/components/jobs/MatchWhy.svelte';

	interface Props {
		job: JobView;
		jobMeta: JobMetadata;
		/** A TV disc: the row reads Show and keys its match on the series. */
		isTv: boolean;
		/** An action shown at the end of the row (the job page's Search again). */
		action?: Snippet;
	}

	let { job, jobMeta, isTv, action }: Props = $props();

	let missLine = $derived(missReason(job));
	// A missed identify's title is the disc's own, so it is not a match yet.
	let isMiss = $derived(isIdentifyMiss(job));
	// Why the applied title was chosen; a miss has no match to explain (its closest candidate is in the miss line).
	let whyMatch = $derived(isMiss ? null : identifyReportOf(job));
	// A CD's match is a release: no video kind or year after it, and Search finds a release.
	let isCd = $derived(job.disc_type === 'cd');
	let matchDetail = $derived(isCd ? '' : matchDetailLine(job, isTv, jobMeta.video_type));
	let searchFor = $derived(isTv ? 'show' : isCd ? 'release' : 'title');
	let showProvider = $derived(matchProviderLabel(job));
</script>

<div class="disc-review-widget-row" data-testid="match-row">
	<dt>{isTv ? 'Show' : 'Match'}</dt>
	<dd>
		{#if jobMeta.imdb_id}
			{@const href = idLink(CROSS_REFERENCE_ID, jobMeta.imdb_id)}
			<a {href} target="_blank" rel="noopener noreferrer" class="badge badge-imdb">{idLabel(CROSS_REFERENCE_ID)}</a>
			<a {href} target="_blank" rel="noopener noreferrer" class="disc-review-widget-ext-id">{jobMeta.imdb_id}</a
			>{#if matchDetail}<span class="disc-review-widget-muted">, {matchDetail}</span>{/if}
		{:else if !isUnmatched(job, jobMeta, isTv)}
			<span>{showProvider ? `Matched on ${showProvider}` : 'Set by hand'}</span>{#if matchDetail}<span
					class="disc-review-widget-muted">, {matchDetail}</span
				>{/if}
		{:else}
			<span class="disc-review-widget-needs">{isTv ? 'Needs show' : 'No match'}</span><span
				class="disc-review-widget-muted"
				data-testid={missLine ? 'identify-miss-reason' : undefined}
				>, {missLine ?? `pick a ${searchFor} with Search`}</span
			>
		{/if}
		<MatchWhy report={whyMatch} setByHand={job.identity_provenance?.title === 'manual'} />
		{@render action?.()}
	</dd>
</div>
