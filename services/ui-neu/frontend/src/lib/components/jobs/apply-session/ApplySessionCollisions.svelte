<script lang="ts">
	// The apply dialog's view of the output paths that stopped a session apply,
	// and whether Overwrite can get past them. Parked (applied before the rip),
	// the apply landed and they are a warning: Apply keeps the park, and Apply
	// and overwrite re-applies so the rip-complete fan-out overwrites them.
	import CollisionList from '../CollisionList.svelte';
	import { hasCrossJobCollision, hasDuplicateInRequest } from '$lib/sessions/apply-collisions';
	import type { CollisionInfo } from '$lib/types/api.gen';

	interface Props {
		/** The output paths that stopped the apply. */
		collisions: CollisionInfo[];
		/** The applying job: collisions it owns get no owner suffix and are not cross-job. */
		jobId: string;
		/** True while an apply request is in flight. */
		submitting: boolean;
		/** The apply parked before the rip: the collisions are a warning, not a refusal. */
		parked?: boolean;
		/** Called when the user cancels (or, parked, keeps the apply as it is). */
		onclose: () => void;
		/** Called when the user confirms Overwrite. */
		onoverwrite: () => void;
	}

	let { collisions, jobId, submitting, parked = false, onclose, onoverwrite }: Props = $props();

	const duplicateInRequest = $derived(hasDuplicateInRequest(collisions));
	const crossJobCollision = $derived(hasCrossJobCollision(collisions, jobId));
</script>

<p class="apply-session-collision-intro">
	{parked
		? 'Applied. When the rip finishes, its outputs would collide with:'
		: "This session can't be applied because of path collisions:"}
</p>
<CollisionList {collisions} {jobId} />

{#if crossJobCollision}
	<p class="apply-session-collision-note" data-testid="cross-job-collision-notice">
		{parked
			? "Some outputs are owned by another job. The session is held when the rip finishes until that job's output is removed."
			: "Some outputs are owned by another job. Cancel, or delete that job's output first."}
	</p>
{:else if duplicateInRequest}
	<p class="apply-session-collision-note">
		Two or more tracks resolve to the same output path - the session's template doesn't differentiate per track. Pick a
		session whose template includes <code>{'{track}'}</code>
		(e.g. <em>Movie -> Archive MKV</em>), or rip with a single-track preset.
		<strong>Overwrite</strong> won't help here.
	</p>
{:else if parked}
	<p class="apply-session-collision-note">
		Paths can still change before the rip ends. <strong>Apply and overwrite</strong> replaces these files when it
		finishes; with <strong>Apply</strong>, the session is held then until they are removed.
	</p>
{:else}
	<p class="apply-session-collision-note">
		Confirm <strong>Overwrite</strong> to queue anyway. The transcoder writes to
		<code>.arm-inprogress</code> first, so partial writes never replace the existing file.
	</p>
{/if}

<div class="modal-actions">
	{#if parked}
		<button type="button" data-testid="apply-session-keep" onclick={onclose} class="btn btn-ghost">Apply</button>
	{:else}
		<button type="button" onclick={onclose} class="btn btn-ghost"> Cancel </button>
	{/if}
	{#if !crossJobCollision && !duplicateInRequest}
		<button
			type="button"
			data-testid="apply-session-overwrite"
			disabled={submitting}
			onclick={onoverwrite}
			class="btn btn-danger"
		>
			{submitting ? 'Applying...' : parked ? 'Apply and overwrite' : 'Overwrite'}
		</button>
	{/if}
</div>

<style>
	.apply-session-collision-intro {
		margin-top: 0.5rem;
		font-size: 0.875rem;
		color: var(--color-text-muted);
	}
	.apply-session-collision-note {
		margin-top: 0.75rem;
		font-size: 0.875rem;
		color: var(--color-text-muted);
	}
</style>
