<script lang="ts">
	// The review banner: a Banner region built from a ReviewBannerSpec, with
	// the earlier rip's line (or the spec's detail) under the headline and the
	// spec's actions at the trailing edge.
	import type { Snippet } from 'svelte';
	import Banner from '$lib/components/shared/Banner.svelte';
	import ReviewBannerActions from './ReviewBannerActions.svelte';
	import type { ReviewBannerSpec } from '$lib/jobs/review-card';

	interface Props {
		spec: ReviewBannerSpec;
		onabandon?: () => void;
		onusematch?: () => void;
		onsearch?: () => void;
		onapplysession?: () => void;
		/** The accept is running: Use this title is disabled. */
		busy?: boolean;
		/** The caller's start buttons (ReviewStartButtons), for the 'start' action. */
		startButtons?: Snippet;
		/** Content on the headline's line (the review countdown). */
		aside?: Snippet;
		/** The detail line; without it the spec's detail prints. */
		children?: Snippet;
	}

	let {
		spec,
		onabandon,
		onusematch,
		onsearch,
		onapplysession,
		busy = false,
		startButtons,
		aside,
		children
	}: Props = $props();
</script>

{#snippet detail()}
	{#if children}{@render children()}{:else}{spec.detail}{/if}
{/snippet}

{#snippet actions()}
	<ReviewBannerActions
		actions={spec.actions}
		{startButtons}
		{onabandon}
		{onusematch}
		{onsearch}
		{onapplysession}
		{busy}
	/>
{/snippet}

<Banner
	tone={spec.tone}
	icon={spec.icon}
	filled={spec.filled}
	headline={spec.headline}
	role="region"
	data-testid="review-banner"
	{aside}
	children={children || spec.detail ? detail : undefined}
	actions={spec.actions.length > 0 ? actions : undefined}
/>
