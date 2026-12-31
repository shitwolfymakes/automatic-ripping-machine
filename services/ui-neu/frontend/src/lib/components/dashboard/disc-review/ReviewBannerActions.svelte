<script lang="ts">
	// The review banner's buttons, in the spec's order: the caller's start
	// buttons, Use this title, Search, Apply session, Abandon. A button whose
	// callback the caller left out is not drawn.
	import type { Snippet } from 'svelte';
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import type { ReviewBannerAction } from '$lib/jobs/review-card';

	interface Props {
		actions: ReviewBannerAction[];
		/** The caller's start buttons (ReviewStartButtons), for 'start'. */
		startButtons?: Snippet;
		onabandon?: () => void;
		onusematch?: () => void;
		onsearch?: () => void;
		onapplysession?: () => void;
	}

	let { actions, startButtons, onabandon, onusematch, onsearch, onapplysession }: Props = $props();

	// Search reads "Search instead" beside a match it would replace.
	let searchLabel = $derived(actions.includes('use-match') ? 'Search instead' : 'Search');
</script>

{#each actions as action (action)}
	{#if action === 'start' && startButtons}
		{@render startButtons()}
	{:else if action === 'use-match' && onusematch}
		<button type="button" class="btn btn-primary" onclick={onusematch}>Use this title</button>
	{:else if action === 'search' && onsearch}
		<button type="button" class="btn" onclick={onsearch}>{searchLabel}</button>
	{:else if action === 'apply-session' && onapplysession}
		<button type="button" class="btn btn-primary" onclick={onapplysession}>Apply session</button>
	{:else if action === 'abandon' && onabandon}
		<button type="button" class="btn btn-warning" onclick={onabandon}>
			<Glyph name="ban" class="h-4.5 w-4.5" />Abandon
		</button>
	{/if}
{/each}
