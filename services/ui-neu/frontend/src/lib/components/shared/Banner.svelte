<script lang="ts">
	// A full-width notice in the .banner block: a leading block with the tone's
	// colour and the given icon, a headline, an optional detail line (children),
	// an optional aside on the headline's line (a countdown) and an action row.
	// Given role="region", it is labelled by its own headline; any other role or
	// live region passes through as the caller sets it.
	import type { Snippet } from 'svelte';
	import type { HTMLAttributes } from 'svelte/elements';
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import type { IconName } from '$lib/ui/icons/icon-names';
	import type { BannerTone } from '$lib/ui/banner';

	interface Props extends Omit<HTMLAttributes<HTMLDivElement>, 'title'> {
		tone: BannerTone;
		icon: IconName;
		/** The icon's filled form (a pause circle, a check circle). */
		filled?: boolean;
		headline: string;
		class?: string;
		/** The detail line under the headline. */
		children?: Snippet;
		/** Content after the headline on its line (the review countdown). */
		aside?: Snippet;
		/** The buttons at the trailing edge. */
		actions?: Snippet;
	}

	let {
		tone,
		icon,
		filled = false,
		headline,
		class: className = '',
		children,
		aside,
		actions,
		role,
		...rest
	}: Props = $props();

	// Svelte trims the whitespace around a block, so the space before the aside
	// rides on the headline text: the region's name reads "starts in 0m 42s".
	const headlineId = $props.id();
	let labelledBy = $derived(role === 'region' ? headlineId : undefined);
</script>

<div class="banner banner-{tone} {className}" {role} aria-labelledby={labelledBy} {...rest}>
	<div class="banner-block"><Glyph name={icon} class="h-6 w-6" {filled} /></div>
	<div class="banner-body">
		<p class="banner-headline" id={headlineId}>
			<span>{aside ? `${headline} ` : headline}</span>{#if aside}{@render aside()}{/if}
		</p>
		{#if children}<div class="banner-detail">{@render children()}</div>{/if}
	</div>
	{#if actions}<div class="banner-actions">{@render actions()}</div>{/if}
</div>
