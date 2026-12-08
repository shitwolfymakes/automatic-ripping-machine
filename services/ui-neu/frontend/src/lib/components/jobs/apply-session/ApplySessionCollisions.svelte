<script lang="ts">
	// The apply dialog's view of the output paths that stopped a session apply,
	// and whether Overwrite can get past them.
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
		/** Called when the user cancels. */
		onclose: () => void;
		/** Called when the user confirms Overwrite. */
		onoverwrite: () => void;
	}

	let { collisions, jobId, submitting, onclose, onoverwrite }: Props = $props();

	const duplicateInRequest = $derived(hasDuplicateInRequest(collisions));
	const crossJobCollision = $derived(hasCrossJobCollision(collisions, jobId));
</script>

<p class="apply-session-collision-intro">This session can't be applied because of path collisions:</p>
<CollisionList {collisions} {jobId} />

{#if crossJobCollision}
	<p class="apply-session-collision-note" data-testid="cross-job-collision-notice">
		Some outputs are owned by another job. Cancel, or delete that job's output first.
	</p>
{:else if duplicateInRequest}
	<p class="apply-session-collision-note">
		Two or more tracks resolve to the same output path - the session's template doesn't differentiate per track. Pick a
		session whose template includes <code>{'{track}'}</code>
		(e.g. <em>Movie -> Archive MKV</em>), or rip with a single-track preset.
		<strong>Overwrite</strong> won't help here.
	</p>
{:else}
	<p class="apply-session-collision-note">
		Confirm <strong>Overwrite</strong> to queue anyway. The transcoder writes to
		<code>.arm-inprogress</code> first, so partial writes never replace the existing file.
	</p>
{/if}

<div class="modal-actions">
	<button type="button" onclick={onclose} class="btn btn-ghost"> Cancel </button>
	{#if !crossJobCollision && !duplicateInRequest}
		<button
			type="button"
			data-testid="apply-session-overwrite"
			disabled={submitting}
			onclick={onoverwrite}
			class="btn btn-danger"
		>
			{submitting ? 'Applying...' : 'Overwrite'}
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
