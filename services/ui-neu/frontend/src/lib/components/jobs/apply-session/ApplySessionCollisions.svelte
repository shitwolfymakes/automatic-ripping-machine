<script lang="ts">
	// The apply dialog's view of the output paths that stopped a session apply,
	// and whether Overwrite can get past them. Parked (applied before the rip),
	// the apply landed and they are a warning: Apply keeps the park, and Apply
	// and overwrite re-applies so the rip-complete fan-out overwrites them.
	// Paths two tracks share are explained one by one, with the fixes their
	// cause allows. Paths another job made name that job; when each is a
	// finished earlier rip of this disc, Replace re-applies taking them over.
	import CollisionList from '../CollisionList.svelte';
	import DuplicateCollision from '../DuplicateCollision.svelte';
	import HoldingJobNotes from '../HoldingJobNotes.svelte';
	import {
		clearableTrackIds,
		hasCrossJobCollision,
		holdingJobs,
		offersEpisodeScreen,
		replaceJobIds,
		splitDuplicates
	} from '$lib/sessions/apply-collisions';
	import type { CollisionInfo, TrackView } from '$lib/types/api.gen';

	interface Props {
		/** The output paths that stopped the apply. */
		collisions: CollisionInfo[];
		/** The applying job: collisions it owns are not cross-job. */
		jobId: string;
		/** The job's tracks, to name the ones that share a path. */
		tracks?: Pick<TrackView, 'id' | 'index'>[];
		/** True while an apply request is in flight. */
		submitting: boolean;
		/** The apply parked before the rip: the collisions are a warning, not a refusal. */
		parked?: boolean;
		/** Called when the user cancels (or, parked, keeps the apply as it is). */
		onclose: () => void;
		/** Called when the user confirms Overwrite. */
		onoverwrite: () => void;
		/** Called with the earlier rips whose output Replace takes over. */
		onreplace: (jobIds: string[]) => void;
		/** Called with the tracks whose filename overrides to revert before applying again. */
		onclearoverrides?: (trackIds: string[]) => void;
		/** Opens the job's episode screen; leave it out where there is none to open. */
		onopenepisodes?: () => void;
	}

	let {
		collisions,
		jobId,
		tracks = [],
		submitting,
		parked = false,
		onclose,
		onoverwrite,
		onreplace,
		onclearoverrides,
		onopenepisodes
	}: Props = $props();

	const split = $derived(splitDuplicates(collisions));
	const duplicateInRequest = $derived(split.duplicates.length > 0);
	const crossJobCollision = $derived(hasCrossJobCollision(collisions, jobId));
	const holders = $derived(holdingJobs(collisions, jobId));
	// Before the rip there is nothing to replace yet: the job page offers Replace once the session is held.
	const replaceIds = $derived(parked ? null : replaceJobIds(collisions, jobId));
	const replaceableAll = $derived(replaceJobIds(collisions, jobId) !== null);
	const clearable = $derived(clearableTrackIds(collisions));
	const episodeScreen = $derived(onopenepisodes !== undefined && offersEpisodeScreen(collisions));
</script>

{#if split.others.length > 0}
	<p class="apply-session-collision-intro">
		{parked
			? 'Applied. When the rip finishes, its outputs would collide with:'
			: "This session can't be applied because of path collisions:"}
	</p>
	<CollisionList collisions={split.others} />
{/if}
{#if holders}
	<HoldingJobNotes {holders} />
{/if}
{#each split.duplicates as c (c.output_path)}
	<DuplicateCollision collision={c} {parked} {tracks} />
{/each}

<!-- A shared path needs no note of its own: each one above says why the tracks share it and why Overwrite is not offered. -->
{#if crossJobCollision && holders && holders.length > 0}
	{#if parked && replaceableAll}
		<p class="apply-session-collision-note" data-testid="cross-job-collision-notice">
			When the rip finishes, the session is held and the job page offers to replace the earlier rip's output.
		</p>
	{/if}
{:else if crossJobCollision}
	<p class="apply-session-collision-note" data-testid="cross-job-collision-notice">
		{parked
			? "Some outputs are owned by another job. The session is held when the rip finishes until that job's output is removed."
			: "Some outputs are owned by another job. Cancel, or delete that job's output first."}
	</p>
{:else if duplicateInRequest}{:else if parked}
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
	{#if episodeScreen}
		<button type="button" data-testid="apply-session-open-episodes" onclick={onopenepisodes} class="btn btn-ghost">
			Open episode screen
		</button>
	{/if}
	{#if onclearoverrides && clearable.length > 0}
		<button
			type="button"
			data-testid="apply-session-clear-overrides"
			disabled={submitting}
			onclick={() => onclearoverrides(clearable)}
			class="btn btn-primary"
		>
			{submitting ? 'Applying...' : 'Clear overrides and apply'}
		</button>
	{/if}
	{#if replaceIds}
		{@const ids = replaceIds}
		<button
			type="button"
			data-testid="apply-session-replace"
			disabled={submitting}
			onclick={() => onreplace(ids)}
			class="btn btn-danger"
		>
			{submitting ? 'Applying...' : "Replace the earlier rip's output"}
		</button>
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
