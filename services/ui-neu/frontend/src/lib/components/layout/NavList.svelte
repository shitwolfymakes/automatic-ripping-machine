<script lang="ts">
	import { isActive, type NavItem } from '$lib/layout/nav';
	import Glyph from '$lib/components/shared/Glyph.svelte';

	let {
		items,
		pathname,
		notificationCount,
		onnavigate
	}: {
		items: NavItem[];
		pathname: string;
		notificationCount: number | null;
		onnavigate?: () => void;
	} = $props();
</script>

<nav class="nav flex-1 overflow-y-auto">
	{#each items as item (item.href)}
		<a href={item.href} onclick={onnavigate} data-active={isActive(item.href, pathname) || undefined} class="nav-item">
			<Glyph name={item.icon} class="h-5 w-5" />
			{item.label}
			{#if item.href === '/notifications' && (notificationCount ?? 0) > 0}
				<span class="nav-badge">{notificationCount}</span>
			{/if}
		</a>
	{/each}
</nav>
