<script lang="ts">
	import Alert from '$lib/components/shared/Alert.svelte';
	// One note per session parked on a job for a reason the operator can act
	// on: what holds it, and what releases it (a Settings link, or for output
	// collisions the colliding paths and a re-apply with overwrite, or one
	// replacing an earlier rip of this disc that made them; a path two tracks
	// share says why they share it). Every note can be withdrawn. A session
	// parked with nothing wrong has no note, only its Withdraw button.
	import { applySession, withdrawParkedSession } from '$lib/api/jobs';
	import { collisionsFromApplyError, splitDuplicates } from '$lib/sessions/apply-collisions';
	import { parkedNotes, plainParked, type ParkedNote } from '$lib/sessions/parked-session';
	import { errorMessage } from '$lib/utils/errors';
	import CollisionList from './CollisionList.svelte';
	import DuplicateCollision from './DuplicateCollision.svelte';
	import HoldingJobNotes from './HoldingJobNotes.svelte';
	import type { ApplySessionResponse, CollisionInfo, JobView, TrackView } from '$lib/types/api.gen';

	interface Props {
		job: JobView;
		/** The job's tracks, to name the ones that share a path. */
		tracks?: Pick<TrackView, 'id' | 'index'>[];
		/** Session id -> name. */
		sessionNames: Map<string, string>;
		/** Whether the viewer may apply sessions (shows the overwrite, replace and withdraw actions). */
		canAct: boolean;
		/** Called once a re-apply with overwrite (or replace) lands. */
		onapplied: (resp: ApplySessionResponse) => void;
		/** Called once a parked session is withdrawn, to refresh the job. */
		onwithdrawn: () => void;
	}

	let { job, tracks = [], sessionNames, canAct, onapplied, onwithdrawn }: Props = $props();

	let submitting = $state<string | null>(null);
	// The note whose overwrite, replace or withdraw failed, why, and the paths a
	// 409 says still collide. They are newer than the note's recorded list, so the
	// whole note is written from them: its paths, its holders and what it offers.
	let failed = $state<{ applicationId: string; message: string; collisions: CollisionInfo[] } | null>(null);
	const notes = $derived(parkedNotes(job, sessionNames, failed));
	const plain = $derived(canAct ? plainParked(job, sessionNames) : []);

	// Withdraw the parked session: it ends cancelled.
	async function withdraw(applicationId: string): Promise<void> {
		submitting = applicationId;
		failed = null;
		try {
			await withdrawParkedSession(job.id, applicationId);
			onwithdrawn();
		} catch (e) {
			failed = { applicationId, message: errorMessage(e, 'Withdraw failed'), collisions: [] };
		} finally {
			submitting = null;
		}
	}

	// Re-apply with overwrite; `replaceJobIds` names the earlier rips whose output it replaces.
	async function overwrite(note: ParkedNote, replaceJobIds?: string[]): Promise<void> {
		submitting = note.applicationId;
		failed = null;
		try {
			onapplied(
				await applySession(job.id, {
					session_id: note.sessionId,
					overwrite: true,
					...(replaceJobIds ? { replace_job_ids: replaceJobIds } : {})
				})
			);
		} catch (e) {
			const collisions = collisionsFromApplyError(e);
			const verb = replaceJobIds ? 'Replace' : 'Overwrite';
			failed = {
				applicationId: note.applicationId,
				message: collisions ? `${verb} refused: these paths still collide.` : errorMessage(e, `${verb} failed`),
				collisions: collisions ?? []
			};
		} finally {
			submitting = null;
		}
	}
</script>

{#each notes as note (note.applicationId)}
	{@const split = splitDuplicates(note.collisions)}
	<Alert tone="warning" title={note.title} role="status" data-testid="parked-note">
		{#if note.body}
			<p class="alert-body">
				{note.body}{#if note.link}
					<a href={note.link.href} class="parked-session-note-link">{note.link.label}</a>.{/if}
			</p>
		{/if}
		<HoldingJobNotes holders={note.holders} />
		{#if split.others.length > 0}
			<CollisionList collisions={split.others} />
		{/if}
		{#each split.duplicates as c (c.output_path)}
			<DuplicateCollision collision={c} {tracks} />
		{/each}
		{#if canAct && failed?.applicationId === note.applicationId}
			<p class="field-error" data-testid="parked-note-error">{failed.message}</p>
		{/if}
		{#if note.replaceJobIds && canAct}
			{@const replaceJobIds = note.replaceJobIds}
			<button
				type="button"
				data-testid="parked-note-replace"
				disabled={submitting !== null}
				onclick={() => overwrite(note, replaceJobIds)}
				class="btn btn-danger btn-sm parked-session-note-action"
			>
				{submitting === note.applicationId ? 'Applying...' : "Replace the earlier rip's output"}
			</button>
		{/if}
		{#if note.canOverwrite && canAct}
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
		{#if canAct}
			<button
				type="button"
				data-testid="parked-note-withdraw"
				disabled={submitting !== null}
				onclick={() => withdraw(note.applicationId)}
				class="btn btn-ghost btn-sm parked-session-note-action"
			>
				Withdraw
			</button>
		{/if}
	</Alert>
{/each}

{#each plain as parked (parked.applicationId)}
	<div data-testid="parked-plain">
		<button
			type="button"
			data-testid="parked-plain-withdraw"
			disabled={submitting !== null}
			onclick={() => withdraw(parked.applicationId)}
			class="btn btn-ghost btn-sm"
		>
			Withdraw {parked.name}
		</button>
		{#if failed?.applicationId === parked.applicationId}
			<p class="field-error" data-testid="parked-note-error">{failed.message}</p>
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
