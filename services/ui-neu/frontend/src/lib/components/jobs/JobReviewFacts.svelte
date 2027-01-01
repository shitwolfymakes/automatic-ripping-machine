<script lang="ts">
	import type { JobView, TrackView } from '$lib/types/api.gen';
	import type { JobMetadata } from '$lib/jobs/metadata';
	import type { ReviewGate } from '$lib/jobs/review-gate';
	import type { SearchTab } from '$lib/stores/job-panels.svelte';
	import { episodeStatus } from '$lib/episodes/status';
	import { ripPlanSummary } from '$lib/jobs/rip-plan';
	import { hasVersionSets } from '$lib/jobs/version-sets';
	import { videoKindOf } from '$lib/jobs/type';
	import MatchFact from '$lib/components/shared/facts/MatchFact.svelte';
	import EpisodesFact from '$lib/components/shared/facts/EpisodesFact.svelte';
	import VersionsFact from '$lib/components/shared/facts/VersionsFact.svelte';
	import RipPlanFact from '$lib/components/shared/facts/RipPlanFact.svelte';
	import RipWarning from '$lib/components/shared/facts/RipWarning.svelte';
	import FactRows from '$lib/components/shared/facts/FactRows.svelte';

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
		/** Opens the Title or Episodes tab. */
		onsearch: (tab: SearchTab) => void;
		/** Opens the apply-session dialog. */
		onchangesession: () => void;
		/** Called with the new policy: true for one version per film, false for every version. */
		onsetversions: (one: boolean) => void | Promise<void>;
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
	let { isVideo, isTv } = $derived(videoKindOf(job.disc_type, job.media_type));
	let episodeRow = $derived(isTv ? episodeStatus(job, tracks, matching) : null);
	let showVersions = $derived(isVideo && hasVersionSets(tracks));
	let plan = $derived(gate.ripStarted ? null : ripPlanSummary(tracks, job));
	// None set while the job can still take a session: before the rip, or ripped and waiting for one.
	// Otherwise an unknown name means one was applied after the rip or routed by default: no row.
	let waitingForSession = $derived(!gate.ripStarted || gate.isPostRip || gate.rippedNeedsIdentity);
	let session = $derived(sessionName ?? (waitingForSession ? 'None set' : null));
</script>

{#snippet searchAgain()}
	{#if job.actions.can_resolve}
		<button type="button" class="disc-review-widget-link shrink-0" onclick={() => onsearch('title')}
			>Search again</button
		>
	{/if}
{/snippet}

<FactRows>
	{#if isVideo || isMusic}
		<MatchFact {job} {jobMeta} {isTv} action={searchAgain} />
	{/if}
	{#if episodeRow}
		<!-- The Episodes tab is there only while the identity can still change; after that the row is text. -->
		<EpisodesFact status={episodeRow} onopen={job.actions.can_resolve ? () => onsearch('episodes') : undefined} />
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
		<VersionsFact
			{job}
			{jobMeta}
			canEdit={canEdit && !gate.ripStarted}
			sessionApplied={sessionName != null}
			{onsetversions}
		/>
	{/if}
	{#if plan}
		<RipPlanFact {tracks} />
	{/if}
</FactRows>
<RipWarning {plan} />
