<script lang="ts">
	// The output paths a session's outputs collide with, each with how it is
	// taken (and the other job holding it, if one does).
	import { collisionLabel, collisionOwnerSuffix } from '$lib/sessions/apply-collisions';
	import type { CollisionInfo } from '$lib/types/api.gen';

	interface Props {
		collisions: CollisionInfo[];
		/** The job the session applies to: paths it holds get no owner suffix. */
		jobId: string;
	}

	let { collisions, jobId }: Props = $props();
</script>

<ul class="collision-list">
	{#each collisions as c (c.output_path + c.reason)}
		<li>
			<code class="mono collision-list-path">{c.output_path}</code>
			<span class="collision-list-faint">({collisionLabel(c.reason)}{collisionOwnerSuffix(c, jobId)})</span>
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
