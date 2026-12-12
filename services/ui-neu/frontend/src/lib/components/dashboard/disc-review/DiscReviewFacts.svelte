<script lang="ts">
	import type { JobView, TrackView } from '$lib/types/api.gen';
	import type { JobMetadata } from '$lib/jobs/metadata';
	import type { EpisodeStatus } from '$lib/episodes/status';
	import { ripPlanSummary, ripPlanWarning } from '$lib/jobs/rip-plan';
	import { failedAttemptLines, missReason } from '$lib/jobs/review';
	import { hasVersionSets } from '$lib/jobs/version-sets';
	import MatchFact from '$lib/components/jobs/facts/MatchFact.svelte';
	import EpisodesFact from '$lib/components/jobs/facts/EpisodesFact.svelte';
	import VersionsFact from '$lib/components/jobs/facts/VersionsFact.svelte';
	import RipPlanFact from '$lib/components/jobs/facts/RipPlanFact.svelte';
	import FactRows from '$lib/components/jobs/facts/FactRows.svelte';
	import { discFactsLine, type SourceRow } from '$lib/jobs/review-card';

	interface Props {
		/** The job the card shows (the loaded detail's, else the list's). */
		job: JobView;
		/** The job's metadata, read once by the card. */
		jobMeta: JobMetadata;
		/** Whether the disc is a video disc. */
		isVideo: boolean;
		/** Whether the card matches episodes (a TV video disc). */
		isTv: boolean;
		/** Whether the disc is an audio CD. */
		isMusic: boolean;
		/** Whether the disc already ripped and awaits a transcode session. */
		isPostRip: boolean;
		/** The Episodes row's state; null hides the row. */
		episodeRow: EpisodeStatus | null;
		/** The Source row's label and value. */
		sourceRow: SourceRow;
		/** The job's tracks: they size the Rip row. */
		tracks: TrackView[];
		/** The job waits at the review gate: the Rip row shows only here. */
		isReviewGate: boolean;
		/** The Session row's text; null hides the row. */
		appliedSession: string | null;
		/** Called by the Season row's "Season not set" link. */
		onopenseason: () => void;
		/** Called by the Episodes row's links. */
		onopenepisodes: () => void;
		/** An admin may change which versions of the film rip. */
		canEditVersions?: boolean;
		/** Called with the new policy: true for one version per film, false for every version. */
		onsetversions?: (one: boolean) => void;
	}

	let {
		job,
		jobMeta,
		isVideo,
		isTv,
		isMusic,
		isPostRip,
		episodeRow,
		sourceRow,
		tracks,
		isReviewGate,
		appliedSession,
		onopenseason,
		onopenepisodes,
		canEditVersions = false,
		onsetversions
	}: Props = $props();

	let missLine = $derived(missReason(job));
	let failedLines = $derived(failedAttemptLines(job));
	let discLine = $derived(discFactsLine(job, jobMeta.titleCount));
	let plan = $derived(isReviewGate ? ripPlanSummary(tracks, job) : null);
	// A whole-disc read still writes the unticked titles: said here so it shows whichever section is open.
	let planWarning = $derived(plan ? ripPlanWarning(plan) : null);
	let showVersions = $derived(isVideo && hasVersionSets(tracks));
</script>

{#snippet failedAttempts()}
	{#each failedLines as line, i (line)}
		<div class="disc-review-widget-row" data-testid="identify-failed-attempts">
			<dt>{i === 0 ? 'Sources' : ''}</dt>
			<dd><span class="disc-review-widget-muted" title={line}>{line}</span></dd>
		</div>
	{/each}
{/snippet}

<FactRows>
	{#if isVideo}
		<MatchFact {job} {jobMeta} {isTv} />
		{@render failedAttempts()}
	{/if}
	{#if isTv && (jobMeta.season || !isPostRip)}
		<div class="disc-review-widget-row" data-testid="season-row">
			<dt>Season</dt>
			<dd>
				{#if jobMeta.season}
					<span>Season {Number(jobMeta.season)}</span>
				{:else}
					<button type="button" class="disc-review-widget-link" onclick={onopenseason}>Season not set</button>
				{/if}
			</dd>
		</div>
	{/if}
	{#if episodeRow}
		<EpisodesFact status={episodeRow} onopen={onopenepisodes} />
	{/if}
	{#if isMusic && missLine}
		<div class="disc-review-widget-row">
			<dt>Match</dt>
			<dd>
				<span class="disc-review-widget-needs">No match</span>
				<span class="disc-review-widget-muted" data-testid="identify-miss-reason">, {missLine}</span>
			</dd>
		</div>
		{@render failedAttempts()}
	{/if}
	{#if jobMeta.artist}
		<div class="disc-review-widget-row">
			<dt>Artist</dt>
			<dd><span class="disc-review-widget-value" title={jobMeta.artist}>{jobMeta.artist}</span></dd>
		</div>
	{/if}
	{#if jobMeta.album}
		<div class="disc-review-widget-row">
			<dt>Album</dt>
			<dd><span class="disc-review-widget-value" title={jobMeta.album}>{jobMeta.album}</span></dd>
		</div>
	{/if}
	{#if discLine}
		<div class="disc-review-widget-row">
			<dt>Disc</dt>
			<dd>
				<span class="disc-review-widget-value" title={discLine}>{discLine}</span>
			</dd>
		</div>
	{/if}
	<div class="disc-review-widget-row">
		<dt>{sourceRow.label}</dt>
		<dd>
			<span class="disc-review-widget-value disc-review-widget-source" title={sourceRow.value}>{sourceRow.value}</span>
		</dd>
	</div>
	{#if showVersions}
		<VersionsFact {job} {jobMeta} canEdit={canEditVersions} {onsetversions} />
	{/if}
	{#if plan}
		<RipPlanFact {tracks} />
	{/if}
	{#if appliedSession}
		<div class="disc-review-widget-row">
			<dt>Session</dt>
			<dd>
				<span class="disc-review-widget-value" title={appliedSession}>{appliedSession}</span>
			</dd>
		</div>
	{/if}
</FactRows>
{#if planWarning}
	<p class="alert alert-warning" data-testid="rip-warning">{planWarning}</p>
{/if}
