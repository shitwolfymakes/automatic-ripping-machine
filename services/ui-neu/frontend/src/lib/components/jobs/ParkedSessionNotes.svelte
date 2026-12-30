<script lang="ts">
	// One note per session parked on a job for a reason the operator can act
	// on: what holds it, and what releases it (a Settings link, or for output
	// collisions the colliding paths and a re-apply with overwrite; a path two
	// tracks share says why they share it).
	import { applySession } from '$lib/api/jobs';
	import { collisionsFromApplyError, splitDuplicates } from '$lib/sessions/apply-collisions';
	import { parkedNotes, type ParkedNote } from '$lib/sessions/parked-session';
	import { errorMessage } from '$lib/utils/errors';
	import CollisionList from './CollisionList.svelte';
	import DuplicateCollision from './DuplicateCollision.svelte';
	import type { ApplySessionResponse, CollisionInfo, JobView, TrackView } from '$lib/types/api.gen';

	interface Props {
		job: JobView;
		/** The job's tracks, to name the ones that share a path. */
		tracks?: Pick<TrackView, 'id' | 'index'>[];
		/** Session id -> name. */
		sessionNames: Map<string, string>;
		/** Whether the viewer may apply sessions (shows the overwrite action). */
		canAct: boolean;
		/** Called once a re-apply with overwrite lands. */
		onapplied: (resp: ApplySessionResponse) => void;
	}

	let { job, tracks = [], sessionNames, canAct, onapplied }: Props = $props();

	const notes = $derived(parkedNotes(job, sessionNames));
	let submitting = $state<string | null>(null);
	// The note whose overwrite failed, why, and the paths a 409 says still
	// collide (they replace the note's recorded list, which is older).
	let failed = $state<{ applicationId: string; message: string; collisions: CollisionInfo[] } | null>(null);

	function collisionsOf(note: ParkedNote): CollisionInfo[] {
		return failed?.applicationId === note.applicationId && failed.collisions.length > 0
			? failed.collisions
			: note.collisions;
	}

	async function overwrite(note: ParkedNote): Promise<void> {
		submitting = note.applicationId;
		failed = null;
		try {
			onapplied(await applySession(job.id, { session_id: note.sessionId, overwrite: true }));
		} catch (e) {
			const collisions = collisionsFromApplyError(e);
			failed = {
				applicationId: note.applicationId,
				message: collisions ? 'Overwrite refused: these paths still collide.' : errorMessage(e, 'Overwrite failed'),
				collisions: collisions ?? []
			};
		} finally {
			submitting = null;
		}
	}
</script>

{#each notes as note (note.applicationId)}
	{@const split = splitDuplicates(collisionsOf(note))}
	<div class="alert alert-warning" role="status" data-testid="parked-note">
		<p class="alert-title">{note.title}</p>
		<p class="alert-body">
			{note.body}{#if note.link}
				<a href={note.link.href} class="parked-session-note-link">{note.link.label}</a>.{/if}
		</p>
		{#if split.others.length > 0}
			<CollisionList collisions={split.others} jobId={job.id} />
		{/if}
		{#each split.duplicates as c (c.output_path)}
			<DuplicateCollision collision={c} {tracks} />
		{/each}
		{#if note.canOverwrite && canAct}
			{#if failed?.applicationId === note.applicationId}
				<p class="field-error" data-testid="parked-note-error">{failed.message}</p>
			{/if}
			<button
				type="button"
				data-testid="parked-note-overwrite"
				disabled={submitting !== null}
				onclick={() => overwrite(note)}
				class="btn btn-danger btn-sm parked-session-note-action"
			>
				{submitting === note.applicationId ? 'Applying...' : 'Apply and overwrite'}
			</button>
		{/if}
	</div>
{/each}

<style>
	.parked-session-note-link {
		text-decoration: underline;
	}
	.parked-session-note-action {
		margin-top: 0.5rem;
	}
</style>
