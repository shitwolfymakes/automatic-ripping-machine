<script lang="ts">
	import Alert from '$lib/components/shared/Alert.svelte';
	import CloseButton from '$lib/components/shared/CloseButton.svelte';
	import { onMount } from 'svelte';
	import type { JobView, TrackView, ScanResult } from '$lib/types/api.gen';
	import { DiscReviewData } from '$lib/stores/disc-review-data.svelte';
	import { DiscReviewJobActions } from '$lib/stores/disc-review-job-actions.svelte';
	import { hasParkedNotes, parkedSessionLine } from '$lib/sessions/parked-session';
	import { removeRawOnAbandon, removeRawOnDelete } from '$lib/stores/config';
	import { rawFolderDeleteNote } from '$lib/jobs/raw-delete-note';
	import { readJobMetadata } from '$lib/jobs/metadata';
	import { isVideoDiscType, videoKindOf } from '$lib/jobs/type';
	import { episodeStatus } from '$lib/episodes/status';
	import { handSetTrackCount } from '$lib/jobs/track-fields';
	import { heldReportOf, previouslyRippedJobId, reviewPhaseBadge } from '$lib/jobs/review';
	import { reviewGateOf } from '$lib/jobs/review-gate';
	import {
		appliedSessionName,
		cancelConfirmMessage,
		cancelWording,
		reviewBanner,
		reviewCountdown,
		reviewFlags,
		reviewSearchSection,
		reviewSourceRow,
		titlesFailedNote
	} from '$lib/jobs/review-card';
	import DiscReviewActions from './disc-review/DiscReviewActions.svelte';
	import DiscReviewFacts from './disc-review/DiscReviewFacts.svelte';
	import PreviouslyRippedDetail from './disc-review/PreviouslyRippedDetail.svelte';
	import CountdownTimer from './CountdownTimer.svelte';
	import PosterImage from '../shared/PosterImage.svelte';
	import ReviewBanner from '../shared/ReviewBanner.svelte';
	import ReviewStartButtons from '../shared/ReviewStartButtons.svelte';
	import TitleSearch from '../match/TitleSearch.svelte';
	import MusicSearch from '../music/MusicSearch.svelte';
	import ApplySessionDialog from '../jobs/ApplySessionDialog.svelte';
	import ConfirmDialog from '../shared/ConfirmDialog.svelte';
	import SkeletonCard from '../shared/SkeletonCard.svelte';
	import JobInfoForm from '../jobs/JobInfoForm.svelte';
	import ReviewTracksTable from '../jobs/ReviewTracksTable.svelte';
	import IdentitySuggestionBanner from '../jobs/IdentitySuggestionBanner.svelte';
	import ParkedSessionNotes from '../jobs/ParkedSessionNotes.svelte';
	import MediaTypeSwitch from '../episodes/MediaTypeSwitch.svelte';
	import EpisodeMatchPanel from '../episodes/EpisodeMatchPanel.svelte';
	import { EpisodeMatching, watchEpisodeMatching } from '$lib/stores/episode-matching.svelte';
	import { isAdmin } from '$lib/stores/auth';
	import { ReviewSections } from '$lib/stores/review-sections.svelte';
	import type { DriveSummary } from '$lib/api/dashboard';
	import { liveSource } from '$lib/drives/summary';

	interface Props {
		job?: JobView;
		/** The dashboard record for the job's drive. A virtual drive still
		 *  reading its source swaps the drive pill for an ISO source chip and
		 *  reroutes Cancel through cancelIsoRip. */
		drive?: DriveSummary | null;
		paused?: boolean;
		/** Review countdown duration (config manual_wait_seconds). Cosmetic — the
		 *  ripper owns the authoritative clock; this only drives the UI timer. */
		manualWaitSeconds?: number;
		onrefresh?: () => void;
		ondismiss?: () => void;
	}

	let { job, drive, paused = false, manualWaitSeconds = 60, onrefresh, ondismiss }: Props = $props();

	// The countdown is frozen by the global pause OR this disc's own pause.
	let countdownPaused = $derived(paused || !!job?.manual_pause);

	const reviewData = new DiscReviewData(() => job?.id);
	const sections = new ReviewSections();
	// The first time a movie reaches review, its titles open (once per card).
	let titlesOpenedByDefault = false;
	$effect(() => {
		if (titlesOpenedByDefault || job?.status !== 'awaiting_review' || job.media_type !== 'movie') return;
		titlesOpenedByDefault = true;
		sections.openByDefault('titles');
	});
	let episodePanel = $state<{ reload: () => Promise<void> } | undefined>(undefined);
	// "Matching episodes..." while the Backend re-matches after a series pick or a
	// flip to TV; job.identity_updated for this job (or a timeout) ends it.
	const matching = new EpisodeMatching();
	let showApplySession = $state(false);
	const actions = new DiscReviewJobActions({ dismiss: () => ondismiss?.(), refresh: () => onrefresh?.() });

	let tracks = $derived<TrackView[]>(reviewData.detail?.tracks ?? []);
	let handSetCount = $derived(handSetTrackCount(tracks));
	let scanTitles = $derived(
		(reviewData.detail?.job?.metadata_json?.scan_result as ScanResult | undefined)?.titles ?? []
	);

	// v3 classifies disc kind via disc_type. cd → music, data → data, the rest
	// are video.
	let isMusic = $derived(job?.disc_type === 'cd');
	let isVideo = $derived(isVideoDiscType(job?.disc_type));
	// Video and music discs always have a titles panel; a data disc only once it has tracks or scanned titles.
	let hasTitles = $derived(isVideo || isMusic || tracks.length > 0 || scanTitles.length > 0);
	// Prefer the reloaded detail (fresh after an apply/resolve) over the list-level
	// `job` prop, so the poster/title update immediately without a full dashboard
	// refresh. Falls back to the prop before the first detail load. Only read
	// inside the `{#if !job}{:else}` branch, where `job` is guaranteed defined.
	let displayJob = $derived((reviewData.detail?.job ?? job) as JobView);
	// The review gate follows the live list status; the other start rules read the loaded detail.
	let gate = $derived(
		reviewGateOf(
			displayJob,
			reviewData.detail?.titles_read,
			actions.titlesRetryPending,
			job?.status ?? displayJob.status
		)
	);
	let {
		isReviewGate,
		rippedNeedsIdentity,
		canStart,
		isPostRip,
		startBlocked,
		titlesFailed,
		wholeDiscOffered,
		retryPending
	} = $derived(gate);
	// MakeMKV's title read: Start waits for it, and a failed read keeps the card with the reason. Read
	// apart from the gate, whose flags carry only the read's state.
	let titlesRead = $derived(reviewData.detail?.titles_read);
	let failedNote = $derived(titlesFailedNote(titlesRead?.failure?.reason, wholeDiscOffered));
	// Episode matching is for TV video discs only, as on the job page.
	let isTv = $derived(videoKindOf(job?.disc_type, displayJob.media_type).isTv);
	let countdown = $derived(reviewCountdown(displayJob, countdownPaused));
	// An ISO rip's drive is a still-enrolled virtual drive; once the rip
	// completes that drive retires and reads as a plain drive, matching the
	// card leaving the dashboard.
	let fromIso = $derived(liveSource(drive) !== null);
	// An ISO source has no tray, so Cancel ejects only a real disc.
	let ejects = $derived(titlesFailed && !fromIso);

	let jobMeta = $derived(readJobMetadata(displayJob.metadata_json, displayJob));

	// on_previously_ripped = hold: this disc matched an earlier rip. No
	// countdown runs; the operator chooses Rip again (Start) or Abandon (Cancel).
	let previousId = $derived(isReviewGate ? previouslyRippedJobId(displayJob) : null);
	// The Cancel confirmation's wording; the raw-files setting decides the partial rip.
	let cancelText = $derived(cancelWording({ ejects, previouslyRipped: !!previousId, fromIso }));
	let cancelMessage = $derived(cancelConfirmMessage(cancelText, $removeRawOnAbandon));
	let previous = $derived(reviewData.detail?.previous_rip ?? null);
	// A confident match identify held for confirmation (auto-apply off).
	let suggestion = $derived(heldReportOf(displayJob));
	// The review countdown shows while the disc waits at the gate; it counts unless paused or held.
	let waitStart = $derived(isReviewGate ? (job?.wait_start_time ?? null) : null);
	let counting = $derived(!!waitStart && !countdown.paused);
	// The state banner: the hold, a failed read, the match, the gate, the finished rip. The held match
	// has its own banner (IdentitySuggestionBanner), drawn under the state banner when another state leads.
	let banner = $derived(
		reviewBanner(reviewFlags(displayJob, gate, { previouslyRipped: !!previousId, titlesRead, counting }))
	);
	let stateBannerShown = $derived(!banner.actions.includes('use-match'));
	// The search the banner's Search opens: the title search on a video disc, MusicBrainz on a CD, none otherwise.
	let searchSection = $derived(reviewSearchSection(isVideo, isMusic));
	// Null off a TV video disc and after the rip; the Episodes button follows it.
	let episodeRow = $derived(
		isTv ? episodeStatus(displayJob, reviewData.detail ? tracks : null, matching.active) : null
	);
	let sourceRow = $derived(reviewSourceRow(displayJob, drive));
	let parkedLine = $derived(parkedSessionLine(displayJob, reviewData.sessionNames));
	let showParkedNotes = $derived(hasParkedNotes(displayJob));
	let appliedSession = $derived(appliedSessionName(parkedLine, jobMeta.pending_session_id, reviewData.sessionNames));

	// Header phase pill. For a post-rip job that already has a session pending
	// or parked but is missing a title, switch the label to NEEDS TITLE;
	// otherwise use the helper's default (post-rip: SESSION HELD with a parked
	// session, else NEEDS SESSION).
	let phaseBadge = $derived.by(() => {
		const b = reviewPhaseBadge(displayJob);
		if (isPostRip && (jobMeta.pending_session_id || parkedLine) && !displayJob.title?.trim()) {
			return { ...b, label: 'RIPPED | NEEDS TITLE' };
		}
		return b;
	});
	// Clean fallback for an unidentified disc: prefer the title, then a
	// generic phrase — never the bare "Untitled".
	let displayTitle = $derived(displayJob.title?.trim() || 'Unidentified disc');

	function handleTitleApply() {
		onrefresh?.();
		reviewData.loadDetail();
	}

	// Picking a show in the match picker goes straight to episode matching.
	function handleSeriesApplied() {
		sections.open('episodes');
		matching.start();
		handleTitleApply();
	}

	function handleMediaTypeChanged(type: 'movie' | 'tv') {
		if (type === 'tv') {
			sections.open('episodes');
			matching.start();
		} else {
			matching.stop();
			sections.close('episodes');
		}
		handleTitleApply();
	}

	// Refreshes the dashboard and reloads the card after a retry; answers where the title read now stands.
	async function refreshAfterRetry() {
		onrefresh?.();
		await reviewData.loadDetail();
		return reviewData.detail?.titles_read?.state;
	}

	function handleSessionApplied() {
		showApplySession = false;
		onrefresh?.();
		reviewData.loadDetail();
	}

	onMount(() => {
		reviewData.loadDetail();
		reviewData.loadSessions();
		// The dashboard refreshes the job prop on every event; the card's own
		// detail (tracks) and the episode panel refresh only for this job.
		const offJobEvents = watchEpisodeMatching(
			() => job?.id,
			matching,
			async () => {
				await reviewData.loadDetail();
				await episodePanel?.reload();
			}
		);
		return () => {
			offJobEvents();
			matching.stop();
		};
	});
</script>

{#if !job}
	<SkeletonCard lines={4} />
{:else}
	{#snippet startButtons()}
		<ReviewStartButtons
			size="md"
			job={displayJob}
			{gate}
			{actions}
			previouslyRipped={!!previousId}
			onstartrip={() => actions.startRip(job, reviewData.detail?.job, () => isReviewGate)}
			onretrytitles={() => actions.retryTitles(job, refreshAfterRetry)}
			onripwholedisc={(copyAs) => actions.ripWholeDisc(job, copyAs)}
		/>
	{/snippet}
	<!-- Timed review gate: cosmetic countdown to auto-start (the ripper owns the real clock). Frozen by the
	     global pause OR this disc's own pause. The timer's pause/resume toggles THIS disc only (per-job
	     manual_pause); it's hidden while globally paused since one disc can't un-pause the whole machine. -->
	{#snippet countdownAside()}
		<CountdownTimer
			startTime={waitStart as string}
			waitSeconds={manualWaitSeconds}
			paused={countdown.paused}
			held={countdown.held}
			onpause={!$isAdmin || paused ? undefined : () => actions.setPaused(job, true)}
			onresume={!$isAdmin || paused ? undefined : () => actions.setPaused(job, false)}
			busy={actions.pauseBusy}
		/>
	{/snippet}
	{#snippet previousDetail()}
		<PreviouslyRippedDetail {previous} loading={reviewData.initialLoading} />
	{/snippet}
	<div class="disc-review-widget" data-source={fromIso ? 'iso' : 'disc'}>
		<!-- The state banner: what the disc waits on, and the buttons that answer it. -->
		{#if stateBannerShown}
			<div class="disc-review-widget-banner disc-review-widget-banner-top">
				<ReviewBanner
					spec={banner}
					{startButtons}
					aside={banner.countdown && waitStart ? countdownAside : undefined}
					children={previousId ? previousDetail : undefined}
					onabandon={$isAdmin && displayJob.actions.can_abandon ? () => (actions.confirmCancel = true) : undefined}
					onapplysession={$isAdmin && displayJob.actions.can_apply ? () => (showApplySession = true) : undefined}
					onsearch={searchSection ? () => sections.open(searchSection) : undefined}
				/>
			</div>
		{/if}
		{#if suggestion}
			<div class="disc-review-widget-banner {stateBannerShown ? '' : 'disc-review-widget-banner-top'}">
				<IdentitySuggestionBanner
					job={displayJob}
					canAct={$isAdmin}
					onaccepted={() => {
						reviewData.loadDetail();
						onrefresh?.();
					}}
					onsearch={() => sections.open(searchSection)}
				/>
			</div>
		{/if}

		<!-- Body: poster, then the title row and one aligned, labeled row per fact. -->
		<div class="disc-review-widget-body">
			<PosterImage
				url={displayJob.poster_url_manual ?? displayJob.poster_url}
				alt=""
				class="disc-review-widget-poster {isMusic ? 'disc-review-widget-poster-square' : ''}"
			/>

			<div class="disc-review-widget-content">
				<div class="disc-review-widget-title-row">
					<span
						class="disc-review-widget-phase-badge"
						style:--phase-accent={phaseBadge.accent}
						style:--phase-ink={phaseBadge.ink}>{phaseBadge.label}</span
					>
					<h3 class="disc-review-widget-title" title={displayTitle}>
						{displayTitle}
						{#if displayJob.year}
							<span class="disc-review-widget-title-year">({displayJob.year})</span>
						{/if}
					</h3>
					<!-- The type picks what Search looks for, so the search row has no Movie/TV toggle of its own. -->
					{#if isVideo && $isAdmin}
						<div class="disc-review-widget-type">
							<MediaTypeSwitch job={displayJob} {handSetCount} onchanged={handleMediaTypeChanged} />
						</div>
					{/if}
				</div>

				<DiscReviewFacts
					job={displayJob}
					{jobMeta}
					{isVideo}
					{isTv}
					{isMusic}
					{isPostRip}
					{episodeRow}
					{sourceRow}
					{tracks}
					{isReviewGate}
					{appliedSession}
					onopenseason={sections.openSeason}
					onopenepisodes={() => sections.open('episodes')}
					canEditRip={$isAdmin && canStart && !rippedNeedsIdentity}
					onsetversions={async (one) => {
						await actions.setVersions(displayJob, one);
						await reviewData.loadDetail();
					}}
					onsetripmethod={async (method) => {
						await actions.setRipMethod(displayJob, method);
						await reviewData.loadDetail();
					}}
				/>
			</div>
		</div>

		{#if showParkedNotes}
			<div class="disc-review-widget-banner stack stack-sm">
				<ParkedSessionNotes
					job={displayJob}
					{tracks}
					sessionNames={reviewData.sessionNames}
					canAct={$isAdmin}
					onapplied={handleSessionApplied}
					onwithdrawn={handleSessionApplied}
				/>
			</div>
		{/if}

		{#if titlesFailed}
			<Alert tone="danger" class="disc-review-widget-error" data-testid="makemkv-failure">
				{titlesRead?.message ?? 'MakeMKV could not read this disc.'}
				{failedNote}
			</Alert>
		{/if}

		<!-- Error banner -->
		{#if actions.errorMessage}
			<Alert tone="danger" class="disc-review-widget-error">
				<div class="flex items-start gap-2">
					<span class="flex-1">{actions.errorMessage}</span>
					<CloseButton
						onclick={actions.dismissError}
						label="Dismiss error"
						class="shrink-0 disc-review-widget-error-dismiss"
					/>
				</div>
			</Alert>
		{/if}

		<!-- Action buttons -->
		<DiscReviewActions
			job={displayJob}
			{sections}
			{actions}
			{isVideo}
			{isMusic}
			{hasTitles}
			{isPostRip}
			{canStart}
			{startBlocked}
			{episodeRow}
			previouslyRipped={!!previousId}
			{fromIso}
			{titlesFailed}
			{retryPending}
			{wholeDiscOffered}
			{ejects}
			bannerActions={stateBannerShown ? banner.actions : []}
			onapplysession={() => (showApplySession = true)}
			oncancel={() => (actions.confirmCancel = true)}
			onstartrip={() => actions.startRip(job, reviewData.detail?.job, () => isReviewGate)}
			onretrytitles={() => actions.retryTitles(job, refreshAfterRetry)}
			onripwholedisc={(copyAs) => actions.ripWholeDisc(job, copyAs)}
		/>

		<!-- Expanded sections -->
		{#if sections.isOpen('title') && isVideo}
			<div class="disc-review-widget-panel">
				<TitleSearch
					job={displayJob}
					onapply={handleTitleApply}
					onseries={handleSeriesApplied}
					initialType={sections.titleInitialType}
				/>
			</div>
		{/if}

		{#if sections.isOpen('episodes') && isTv}
			<div class="disc-review-widget-panel" data-testid="episode-panel">
				<EpisodeMatchPanel
					bind:this={episodePanel}
					job={displayJob}
					{tracks}
					matching={matching.active}
					onchanged={() => reviewData.loadDetail()}
					onsearchseries={sections.searchSeries}
				/>
			</div>
		{/if}

		{#if sections.isOpen('music') && isMusic}
			<div class="disc-review-widget-panel">
				<MusicSearch {job} discTracks={tracks} onapply={handleTitleApply} />
			</div>
		{/if}

		{#if sections.isOpen('titles') && hasTitles}
			<!-- Scanned titles (pre-rip) / tracks (post-rip) -->
			<div class="disc-review-widget-panel">
				{#if reviewData.initialLoading}
					<p class="disc-review-widget-loading">Loading...</p>
				{:else}
					<ReviewTracksTable
						job={displayJob}
						{tracks}
						{scanTitles}
						{isVideo}
						{isTv}
						{isMusic}
						fileNames={reviewData.fileNames}
						titlesPending={titlesRead?.state === 'pending'}
						onrefresh={() => {
							onrefresh?.();
							return reviewData.loadDetail();
						}}
					/>
				{/if}
			</div>
		{/if}

		{#if sections.isOpen('info')}
			<JobInfoForm
				{job}
				{isTv}
				focusField={sections.infoFocus}
				onsaved={(c) => {
					if (isTv && (c.season || c.disc)) matching.start();
				}}
				onrefresh={() => {
					onrefresh?.();
					reviewData.loadDetail();
				}}
			/>
		{/if}
	</div>

	{#if showApplySession}
		<ApplySessionDialog
			{job}
			{tracks}
			onclose={() => (showApplySession = false)}
			onapplied={handleSessionApplied}
			onopenepisodes={isTv ? () => sections.open('episodes') : undefined}
		/>
	{/if}

	<ConfirmDialog
		open={actions.confirmCancel}
		title={cancelText.title}
		message={cancelMessage}
		confirmLabel={cancelText.confirmLabel}
		variant="danger"
		onconfirm={() => actions.cancel(job, fromIso, $removeRawOnAbandon)}
		oncancel={() => (actions.confirmCancel = false)}
	/>

	<ConfirmDialog
		open={actions.confirmDelete}
		title="Delete job"
		message={`Delete this job? Files already in your library are kept. ${rawFolderDeleteNote($removeRawOnDelete)} This cannot be undone.`}
		confirmLabel="Delete"
		variant="danger"
		onconfirm={() => actions.remove(job, $removeRawOnDelete)}
		oncancel={() => (actions.confirmDelete = false)}
	/>
{/if}

<style>
	/* Attention comes from the tinted status bar (primary mixed into the
	   surface) rather than a solid primary fill and ring, so the card reads
	   as the same family as the other cards across every scheme. The parent
	   SectionFrame carries the emphasis for the section as a whole. */
	.disc-review-widget {
		overflow: hidden;
		border: 1px solid var(--color-border);
		border-radius: var(--radius-lg);
		box-shadow: var(--shadow-2);
		background: var(--color-surface);
	}
	/* The banners sit on the body's inset; the first one takes the body's top padding too. */
	.disc-review-widget-banner {
		margin: 0 1.125rem 0.75rem;
	}
	.disc-review-widget-banner-top {
		margin-top: 1.125rem;
	}
	/* :global: forwarded through PosterImage's class prop onto its own img */
	/* Same width as a CD's square cover, at the poster's 2:3. */
	:global(.disc-review-widget-poster) {
		height: 12.28125rem;
		width: 8.1875rem;
		flex-shrink: 0;
		border-radius: var(--radius-sm);
		object-fit: cover;
	}
	/* :global: forwarded through PosterImage's class prop */
	:global(.disc-review-widget-poster-square) {
		height: 8.1875rem;
	}
	@media (max-width: 639px) {
		.disc-review-widget-body {
			gap: 0.75rem;
			padding: 0.875rem;
		}
		.disc-review-widget-banner {
			margin: 0 0.875rem 0.75rem;
		}
		.disc-review-widget-banner-top {
			margin-top: 0.875rem;
		}
		/* :global: forwarded through PosterImage's class prop onto its own img */
		:global(.disc-review-widget-poster) {
			height: 7.875rem;
			width: 5.25rem;
		}
		/* :global: forwarded through PosterImage's class prop */
		:global(.disc-review-widget-poster-square) {
			height: 5.25rem;
		}
	}
	.disc-review-widget-phase-badge {
		flex-shrink: 0;
		border-radius: var(--radius-sm);
		padding: 0.125rem 0.5rem;
		font-size: 0.75rem;
		font-weight: 800;
		text-transform: uppercase;
		letter-spacing: 0.06em;
		color: var(--phase-ink);
		background: var(--phase-accent);
	}
	.disc-review-widget-body {
		display: flex;
		gap: 1.125rem;
		padding: 1.125rem;
	}
	.disc-review-widget-content {
		display: flex;
		min-width: 0;
		flex: 1;
		flex-direction: column;
	}
	/* Badge + title on the left, the TYPE toggle pinned right: the title
	   truncates, the toggle never shrinks. */
	.disc-review-widget-title-row {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.625rem;
		padding-bottom: 0.625rem;
	}
	/* flex-basis 8rem: below that the toggle wraps under the title rather
	   than squeezing it to nothing (phones). */
	.disc-review-widget-title {
		min-width: 0;
		flex: 1 1 8rem;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		font-size: 1.375rem;
		line-height: 1.75rem;
		font-weight: 600;
		color: var(--color-text);
	}
	.disc-review-widget-type {
		flex-shrink: 0;
	}
	.disc-review-widget-title-year {
		font-weight: 400;
		color: var(--color-text-muted);
	}
	.disc-review-widget-loading {
		padding: 1rem;
		font-size: 0.875rem;
		line-height: 1.25rem;
		color: var(--color-text-faint);
	}
	/* :global: set on Alert through its class prop */
	:global(.disc-review-widget-error) {
		border-top: 1px solid color-mix(in srgb, var(--color-danger) 30%, transparent);
		border-radius: 0;
		padding: 0.5rem 1rem;
	}
	/* :global: forwarded through CloseButton's class prop */
	:global(.disc-review-widget-error-dismiss) {
		color: var(--color-danger-text);
	}
	/* :global: set on CloseButton through its class prop */
	:global(.disc-review-widget-error-dismiss:hover) {
		color: var(--color-on-danger-soft);
	}
	.disc-review-widget-panel {
		border-top: 1px solid var(--color-border);
		padding: 1rem;
	}
</style>
