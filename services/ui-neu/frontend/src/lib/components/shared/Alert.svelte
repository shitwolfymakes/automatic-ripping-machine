<script lang="ts">
	// A notice: the tone's icon, an optional title line and the body, in the
	// .alert block. Every notice in the app is one of these, so the icon can
	// never drift from the tone; the lint bans a hand-written alert class.
	import type { Snippet } from 'svelte';
	import type { HTMLAttributes } from 'svelte/elements';
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import type { IconName } from '$lib/ui/icons/icon-names';
	import { ALERT_ICON, type AlertTone } from '$lib/ui/alert';

	interface Props extends Omit<HTMLAttributes<HTMLDivElement>, 'title'> {
		tone?: AlertTone;
		/** The bold first line; the body follows it. */
		title?: string;
		/** An icon in place of the tone's (the pause banner's pause-circle). */
		icon?: IconName;
		/** lg: a page-level banner's padding and radius. */
		size?: 'md' | 'lg';
		class?: string;
		children?: Snippet;
	}

	let { tone = 'info', title, icon, size = 'md', class: className = '', children, ...rest }: Props = $props();
</script>

<div class="alert alert-{tone} {size === 'lg' ? 'alert-lg' : ''} {className}" {...rest}>
	<Glyph name={icon ?? ALERT_ICON[tone]} class="alert-icon" />
	<div class="alert-content">
		{#if title}<p class="alert-title">{title}</p>{/if}
		{@render children?.()}
	</div>
</div>
