<script lang="ts">
	// One output path two or more tracks of a session apply resolve to: the
	// path once, its tracks, why they share it, and how to tell them apart.
	import { duplicateCopy, trackNames } from '$lib/sessions/apply-collisions';
	import type { CollisionInfo, TrackView } from '$lib/types/api.gen';

	interface Props {
		/** A `duplicate_in_request` collision. */
		collision: CollisionInfo;
		/** The apply landed and waits for the rip: the copy is a warning. */
		parked?: boolean;
		/** The job's tracks, to name the colliding ones. */
		tracks?: Pick<TrackView, 'id' | 'index'>[];
	}

	let { collision, parked = false, tracks = [] }: Props = $props();

	const copy = $derived(duplicateCopy(collision, parked));
	const names = $derived(trackNames(collision.track_ids ?? [], tracks));
</script>

<div class="stack stack-sm duplicate-collision" data-testid="duplicate-collision">
	<p class="duplicate-collision-headline">{copy.headline}</p>
	<code class="mono duplicate-collision-path">{collision.output_path}</code>
	{#if names.length > 0}
		<p data-testid="duplicate-collision-tracks"><strong>Tracks</strong> {names.join(', ')}</p>
	{/if}
	{#if copy.why}
		<p data-testid="duplicate-collision-why"><strong>Why</strong> {copy.why}</p>
	{/if}
	{#if copy.advice}
		<p data-testid="duplicate-collision-advice">{copy.advice}</p>
	{/if}
	<p>
		{#if copy.clearedName}
			Clearing the overrides gives names like <code class="mono">{copy.clearedName}</code>.
		{/if}
		{copy.overwriteNote}
	</p>
</div>

<style>
	.duplicate-collision {
		margin-top: 0.5rem;
		font-size: 0.875rem;
		color: var(--color-text-muted);
	}
	.duplicate-collision-headline,
	.duplicate-collision-path {
		color: var(--color-text);
	}
</style>
