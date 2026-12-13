<script lang="ts">
	import type { JobView, TrackView } from '$lib/types/api.gen';
	import type { JobMetadata } from '$lib/jobs/metadata';
	import type { ReviewGate } from '$lib/jobs/review-gate';
	import type { SearchPart } from '$lib/stores/job-panels.svelte';
	import { episodeStatus } from '$lib/episodes/status';
	import { ripPlanSummary, ripPlanWarning } from '$lib/jobs/rip-plan';
	import { hasVersionSets } from '$lib/jobs/version-sets';
	import { isVideoDiscType } from '$lib/jobs/type';
	import MatchFact from '$lib/components/jobs/facts/MatchFact.svelte';
	import EpisodesFact from '$lib/components/jobs/facts/EpisodesFact.svelte';
	import VersionsFact from '$lib/components/jobs/facts/VersionsFact.svelte';
	import RipPlanFact from '$lib/components/jobs/facts/RipPlanFact.svelte';
	import FactRows from '$lib/components/jobs/facts/FactRows.svelte';

	interface Props {
		job: JobView;
		jobMeta: JobMetadata;
		tracks: TrackView[];
		/** Where the job stands in review: the Versions switch and the Rip row end once the rip starts. */
		gate: ReviewGate;
		/** The session the job will transcode with, or null when none is set. */
		sessionName: string | null;
		/** An admin may change the session and the versions to rip. */
		canEdit: boolean;
		/** Episodes are being re-matched right now. */
		matching?: boolean;
		/** Opens the Search tab on the given part. */
		onsearch: (part: SearchPart) => void;
		/** Opens the apply-session dialog. */
		onchangesession: () => void;
		/** Called with the new policy: true for one version per film, false for every version. */
		onsetversions: (one: boolean) => void;
	}

	let {
		job,
		jobMeta,
		tracks,
		gate,
		sessionName,
		canEdit,
		matching = false,
		onsearch,
		onchangesession,
		onsetversions
	}: Props = $props();

	let isMusic = $derived(job.disc_type === 'cd');
	let isVideo = $derived(isVideoDiscType(job.disc_type));
	let isTv = $derived(isVideo && job.media_type === 'tv');
	let episodeRow = $derived(isTv ? episodeStatus(job, tracks, matching) : null);
	let showVersions = $derived(isVideo && hasVersionSets(tracks));
	let plan = $derived(gate.ripStarted ? null : ripPlanSummary(tracks, job));
	// A whole-disc read still writes the unticked titles.
	let planWarning = $derived(plan ? ripPlanWarning(plan) : null);
	// None set while the job can still take a session: before the rip, or ripped and waiting for one.
	// Otherwise an unknown name means one was applied after the rip or routed by default: no row.
	let waitingForSession = $derived(!gate.ripStarted || gate.isPostRip || gate.rippedNeedsIdentity);
	let session = $derived(sessionName ?? (waitingForSession ? 'None set' : null));
</script>

{#snippet searchAgain()}
	{#if job.actions.can_resolve}
		<button type="button" class="disc-review-widget-link shrink-0" onclick={() => onsearch(isMusic ? 'music' : 'title')}
			>Search again</button
		>
	{/if}
{/snippet}

<FactRows>
	{#if isVideo || isMusic}
		<MatchFact {job} {jobMeta} {isTv} action={searchAgain} />
	{/if}
	{#if episodeRow}
		<EpisodesFact status={episodeRow} onopen={() => onsearch('episodes')} />
	{/if}
	{#if session}
		<div class="disc-review-widget-row" data-testid="session-row">
			<dt>Session</dt>
			<dd>
				<span class="disc-review-widget-value" title={session}>{session}</span>
				{#if canEdit && job.actions.can_apply}
					<button type="button" class="disc-review-widget-link shrink-0" onclick={onchangesession}>Change</button>
				{/if}
			</dd>
		</div>
	{/if}
	{#if showVersions}
		<VersionsFact {job} {jobMeta} canEdit={canEdit && !gate.ripStarted} {onsetversions} />
	{/if}
	{#if plan}
		<RipPlanFact {tracks} />
	{/if}
</FactRows>
{#if planWarning}
	<p class="alert alert-warning" data-testid="rip-warning">{planWarning}</p>
{/if}
