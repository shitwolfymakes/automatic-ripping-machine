<script lang="ts">
	// The output paths a session's outputs collide with, each with how it is
	// taken (and the other job that made it, if one did).
	import { collisionLabel, fileOnDiskSuffix } from '$lib/sessions/apply-collisions';
	import type { CollisionInfo } from '$lib/types/api.gen';

	interface Props {
		collisions: CollisionInfo[];
	}

	let { collisions }: Props = $props();
</script>

<ul class="collision-list">
	{#each collisions as c (c.output_path + c.reason)}
		<li>
			<code class="mono collision-list-path">{c.output_path}</code>
			<span class="collision-list-faint">({collisionLabel(c)})</span>
			{#if fileOnDiskSuffix(c)}
				<span class="collision-list-faint">{fileOnDiskSuffix(c)}</span>
			{/if}
		</li>
	{/each}
</ul>

<style>
	.collision-list {
		margin-top: 0.5rem;
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
		font-size: 0.875rem;
	}
	.collision-list-path {
		color: var(--color-text);
	}
	.collision-list-faint {
		color: var(--color-text-faint);
	}
</style>
