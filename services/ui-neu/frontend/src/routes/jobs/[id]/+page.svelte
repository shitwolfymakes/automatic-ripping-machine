<script lang="ts">
	import Alert from '$lib/components/shared/Alert.svelte';
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import { onMount } from 'svelte';
	import { jobPoster } from '$lib/match/poster';
	import PosterImage from '$lib/components/shared/PosterImage.svelte';
	import type { ResolveResponse, ApplySessionResponse, JobView, ScanResult } from '$lib/types/api.gen';
	import JobFactsGrid from '$lib/components/jobs/JobFactsGrid.svelte';
	import JobNowPanel from '$lib/components/jobs/JobNowPanel.svelte';
	import JobReviewFacts from '$lib/components/jobs/JobReviewFacts.svelte';
	import type { EditableJobField } from '$lib/jobs/fields';
	import JobHeaderActions from '$lib/components/jobs/JobHeaderActions.svelte';
	import JobTitleBar from '$lib/components/jobs/JobTitleBar.svelte';
	import JobTabs from '$lib/components/jobs/JobTabs.svelte';
	import TitleSearch from '$lib/components/match/TitleSearch.svelte';
	import JobTracksTable from '$lib/components/jobs/JobTracksTable.svelte';
	import JobFingerprints from '$lib/components/jobs/JobFingerprints.svelte';
	import JobMusicTracklist from '$lib/components/jobs/JobMusicTracklist.svelte';
	import MusicSearch from '$lib/components/music/MusicSearch.svelte';
	import EpisodeMatchPanel from '$lib/components/episodes/EpisodeMatchPanel.svelte';
	import ApplySessionDialog from '$lib/components/jobs/ApplySessionDialog.svelte';
	import StageRail from '$lib/components/jobs/StageRail.svelte';
	import { railRipProgress } from '$lib/jobs/rip-progress';
	import { wsClient } from '$lib/api/ws';
	import { heldReportOf, isCdMusicBrainzMiss, previouslyRippedJobId } from '$lib/jobs/review';
	import { reviewGateOf } from '$lib/jobs/review-gate';
	import {
		appliedSessionName,
		cancelConfirmMessage,
		cancelWording,
		reviewBanner,
		reviewCountdown,
		reviewFlags
	} from '$lib/jobs/review-card';
	import { parkedSessionNames } from '$lib/sessions/parked-session';
	import { readJobMetadata } from '$lib/jobs/metadata';
	import CountdownTimer from '$lib/components/dashboard/CountdownTimer.svelte';
	import PreviouslyRippedDetail from '$lib/components/dashboard/disc-review/PreviouslyRippedDetail.svelte';
	import ReviewBanner from '$lib/components/shared/ReviewBanner.svelte';
	import ReviewStartButtons from '$lib/components/shared/ReviewStartButtons.svelte';
	import ConfirmDialog from '$lib/components/shared/ConfirmDialog.svelte';
	import { removeRawOnAbandon } from '$lib/stores/config';
	import CloseButton from '$lib/components/shared/CloseButton.svelte';
	import { DiscReviewJobActions } from '$lib/stores/disc-review-job-actions.svelte';
	import { failureReasonOf } from '$lib/jobs/failure';
	import IdentitySuggestionBanner from '$lib/components/jobs/IdentitySuggestionBanner.svelte';
	import ParkedSessionNotes from '$lib/components/jobs/ParkedSessionNotes.svelte';
	import { isLive } from '$lib/jobs/status-groups';
	import { applyNote, identifyNote } from '$lib/jobs/action-notes';
	import { fetchSessions } from '$lib/api/sessions';
	import { buildFactGroups } from '$lib/jobs/fields';
	import LoadState from '$lib/components/shared/LoadState.svelte';
	import SkeletonCard from '$lib/components/shared/SkeletonCard.svelte';
	import JobRawMetadata from '$lib/components/jobs/JobRawMetadata.svelte';
	import JobLogPanel from '$lib/components/jobs/JobLogPanel.svelte';
	import { EpisodeMatching, watchEpisodeMatching } from '$lib/stores/episode-matching.svelte';
	import { isAdmin } from '$lib/stores/auth';
	import { dashboard } from '$lib/stores/dashboard';
	import { JobDetail } from '$lib/stores/job-detail.svelte';
	import { JOB_TABPANEL_ID, JobPanels, jobTabId } from '$lib/stores/job-panels.svelte';

	const jobDetail = new JobDetail(() => $page.params.id ?? '');
	let detail = $derived(jobDetail.detail);
	const panels = new JobPanels();
	// Start rip, the title-read retry and the countdown's pause; each reloads the job once it lands.
	// The page stays put after a start, so there is nothing to dismiss: the refresh is the reload.
	const jobActions = () => new DiscReviewJobActions({ dismiss: () => {}, refresh: () => jobDetail.load() });
	// One per job: an error or a pending title-read retry belongs to the job it happened on.
	let actions = $state.raw(jobActions());
	let episodePanel = $state<{ reload: () => Promise<void> } | undefined>(undefined);

	// "Matching episodes..." while the Backend re-matches after a type flip or a
	// series apply; job.identity_updated for this job (or a timeout) ends it.
	const matching = new EpisodeMatching();

	// Dialog visibility + a transient note shown after a resolve/apply lands.
	let showApply = $state(false);
	let actionNote = $state<string | null>(null);
	let noteTimer: ReturnType<typeof setTimeout> | null = null;

	function flashNote(message: string) {
		actionNote = message;
		if (noteTimer) clearTimeout(noteTimer);
		noteTimer = setTimeout(() => {
			actionNote = null;
		}, 6000);
	}

	function handleIdentified(resp: ResolveResponse) {
		jobDetail.load();
		const note = identifyNote(resp);
		if (note) flashNote(note);
	}

	function handleApplied(resp: ApplySessionResponse) {
		showApply = false;
		jobDetail.load();
		flashNote(applyNote(resp, jobDetail.isPostRip));
	}

	let sessionNames = $state(new Map<string, string>());
	let factGroups = $derived(detail ? buildFactGroups(detail.job, $dashboard.drives, sessionNames) : []);

	function handleTitleApply() {
		panels.show('disc');
		jobDetail.load();
	}

	async function saveFact(field: EditableJobField | 'title', raw: string) {
		if (await jobDetail.saveFact(field, raw)) matching.start();
	}

	const saveSong = (index: number, raw: string) => jobDetail.saveCdField({ field: 'track', index }, raw);

	// The Episodes tab is offered only once the job reads as TV, so it opens after the reload
	// that brings the new media type; opened sooner, the tab bar would drop it back to Disc.
	async function openEpisodesAfterLoad() {
		await jobDetail.load();
		panels.openSearch('episodes');
	}

	function handleSeriesApplied() {
		matching.start();
		void openEpisodesAfterLoad();
	}

	function handleMediaTypeChanged(type: 'movie' | 'tv') {
		if (type === 'tv') {
			matching.start();
			void openEpisodesAfterLoad();
			return;
		}
		matching.stop();
		panels.show('disc');
		jobDetail.load();
	}

	function handleMusicApply() {
		panels.show('disc');
		jobDetail.load();
	}

	// Client-side navigation from one job page to another keeps this component
	// mounted, so onMount never re-runs: reload whenever the route's job id changes
	// (a notification link, or Back/Forward between two jobs).
	let loadedId = $page.params.id ?? '';
	$effect(() => {
		const id = $page.params.id ?? '';
		if (id && id !== loadedId) {
			loadedId = id;
			actions = jobActions();
			panels.forgetLog();
			jobDetail.load();
		}
	});

	onMount(() => {
		let stopped = false;
		wsClient.start();
		fetchSessions()
			.then((s) => (sessionNames = new Map(s.map((x) => [x.id, x.name]))))
			.catch(() => {});
		// Instant status for the job being viewed (ripper and transcode
		// events): refresh only when an event names this job, so other jobs'
		// events don't disturb the page. The 5s poll below stays as
		// reconciliation. Only the identity update ends matching
		// (rip.identify_resolved fires before the episode stage has run).
		const offRipperEvents = watchEpisodeMatching(
			() => $page.params.id,
			matching,
			async () => {
				await jobDetail.load();
				await episodePanel?.reload();
			}
		);
		async function poll() {
			// Never exits while mounted: a finished job can go live again (a new
			// apply), and the next tick picks that up without a remount.
			while (!stopped) {
				await new Promise((r) => setTimeout(r, 5000));
				if (!stopped && detail && isLive(detail.job)) await jobDetail.load({ poll: true });
			}
		}
		jobDetail.load().then(() => poll());
		return () => {
			stopped = true;
			offRipperEvents();
			matching.stop();
		};
	});
</script>

<svelte:head>
	<title>ARM - {detail?.job.title || 'Job Detail'}</title>
</svelte:head>

{#snippet titleSearch(job: JobView)}
	<TitleSearch {job} onapply={handleTitleApply} onseries={handleSeriesApplied} initialType={panels.titleInitialType} />
{/snippet}

<LoadState data={jobDetail.detail} loading={jobDetail.loading} error={jobDetail.error}>
	{#snippet loadingSlot()}
		<SkeletonCard lines={6} />
	{/snippet}
	{#snippet ready(d)}
		{@const job = d.job}
		{@const tracks = d.tracks}
		{@const railJob = { ...job, rip_progress: railRipProgress(job, tracks) }}
		{@const gate = reviewGateOf(job, d.titles_read, actions.titlesRetryPending)}
		{@const previouslyRipped = gate.isReviewGate && !!previouslyRippedJobId(job)}
		{@const tab = panels.shown(job)}
		{@const countdown = reviewCountdown(job, !$dashboard.ripping_enabled || !!job.manual_pause)}
		{@const counting = !!job.wait_start_time && !countdown.paused}
		<!-- The title read decides the banner only until the rip starts: a failure left on a job that went on
		     (a whole-disc copy) or ended must not offer Retry and Abandon again. -->
		{@const titlesRead = gate.ripStarted ? undefined : d.titles_read}
		{@const banner = reviewBanner(reviewFlags(job, gate, { previouslyRipped, titlesRead, counting }))}
		{@const bannerShown = gate.isReviewGate || banner.actions.length > 0}
		{@const stateBannerShown = bannerShown && !banner.actions.includes('use-match')}
		{@const abandonText = cancelWording({ ejects: false, previouslyRipped, fromIso: false })}
		{@const jobMeta = readJobMetadata(job.metadata_json, job)}
		<div class="stack-lg stack">
			<!-- Breadcrumb -->
			<nav class="job-detail-breadcrumb">
				<a href="/" class="job-detail-breadcrumb-link">Dashboard</a>
				<span class="mx-1.5 inline-flex job-detail-breadcrumb-sep"><Glyph name="chevron-right" class="h-3 w-3" /></span>
				<span class="job-detail-breadcrumb-current">{job.title || 'Untitled'}</span>
			</nav>

			{#if actionNote}
				<div data-testid="action-note" class="job-detail-action-note">
					{actionNote}
				</div>
			{/if}

			<!-- Why a parked session is held, and what releases it. -->
			<ParkedSessionNotes
				{job}
				{tracks}
				{sessionNames}
				canAct={$isAdmin && jobDetail.canApply}
				onapplied={handleApplied}
				onwithdrawn={() => jobDetail.load()}
			/>

			<!-- Main header container -->
			<div class="job-detail-header-card">
				<!-- Title bar -->
				<JobTitleBar {job} {jobDetail} onsavetitle={(raw) => saveFact('title', raw)}>
					<JobHeaderActions
						{job}
						{jobDetail}
						{gate}
						{actions}
						bannerActions={stateBannerShown ? banner.actions : []}
						onmediatypechanged={handleMediaTypeChanged}
						onapply={() => (showApply = true)}
						ondelete={() => goto('/')}
					/>
				</JobTitleBar>

				<!-- The state banner: what the disc waits on (the hold, a failed read, the gate, the finished rip) and
				     the buttons that answer it; the heading leaves those buttons out. -->
				{#snippet startButtons()}
					<ReviewStartButtons
						size="md"
						{job}
						{gate}
						{actions}
						{previouslyRipped}
						onstartrip={() => actions.startRip(job, job, () => gate.isReviewGate)}
						onretrytitles={() => actions.retryTitles(job, jobDetail.reloadTitlesRead)}
						onripwholedisc={(copyAs) => actions.ripWholeDisc(job, copyAs)}
					/>
				{/snippet}
				<!-- The review countdown to the automatic start; pausing it pauses this disc only. -->
				{#snippet countdownAside()}
					<CountdownTimer
						startTime={job.wait_start_time as string}
						waitSeconds={$dashboard.review_wait_seconds}
						paused={countdown.paused}
						held={countdown.held}
						onpause={!$isAdmin || !$dashboard.ripping_enabled ? undefined : () => actions.setPaused(job, true)}
						onresume={!$isAdmin || !$dashboard.ripping_enabled ? undefined : () => actions.setPaused(job, false)}
						busy={actions.pauseBusy}
					/>
				{/snippet}
				{#snippet previousDetail()}
					<PreviouslyRippedDetail previous={d.previous_rip ?? null} loading={false} />
				{/snippet}
				{#if stateBannerShown}
					<div class="job-detail-suggestion">
						<ReviewBanner
							spec={banner}
							{startButtons}
							aside={banner.countdown && job.wait_start_time ? countdownAside : undefined}
							children={previouslyRipped ? previousDetail : undefined}
							onabandon={$isAdmin && job.actions.can_abandon ? () => (actions.confirmCancel = true) : undefined}
							onapplysession={$isAdmin && jobDetail.canApply ? () => (showApply = true) : undefined}
							onsearch={$isAdmin && jobDetail.isVideoDisc ? () => panels.openSearch('title') : undefined}
						/>
					</div>
					<ConfirmDialog
						open={actions.confirmCancel}
						title={abandonText.title}
						message={cancelConfirmMessage(abandonText, $removeRawOnAbandon)}
						confirmLabel={abandonText.confirmLabel}
						variant="danger"
						onconfirm={() => actions.cancel(job, false, $removeRawOnAbandon)}
						oncancel={() => (actions.confirmCancel = false)}
					/>
				{/if}

				{#if actions.errorMessage}
					<div class="job-detail-suggestion">
						<Alert tone="danger" role="alert">
							<div class="flex items-start gap-2">
								<span class="flex-1">{actions.errorMessage}</span>
								<CloseButton onclick={actions.dismissError} label="Dismiss error" class="shrink-0" />
							</div>
						</Alert>
					</div>
				{/if}

				<!-- A confident match identify held for confirmation (auto-apply off). -->
				{#if heldReportOf(job)}
					<div class="job-detail-suggestion">
						<IdentitySuggestionBanner {job} canAct={$isAdmin && jobDetail.canResolve} onaccepted={handleIdentified} />
					</div>
				{/if}

				<!-- A CD MusicBrainz missed rips unidentified; its files are named when the rip is applied. -->
				{#if isCdMusicBrainzMiss(job)}
					<div class="job-detail-suggestion">
						<Alert tone="info" title="CD not found in MusicBrainz" data-testid="cd-unidentified-note">
							<p class="alert-body">
								This CD wasn't found in MusicBrainz. ARM rips it unidentified and names the files with what is known
								when the rip is applied: Unknown Artist, Unknown Album and Track NN for anything blank. Edits made after
								that don't rename files already written.
							</p>
						</Alert>
					</div>
				{/if}

				<!-- A TV disc with no show id: its episodes can't be matched automatically. -->
				{#if $isAdmin && jobDetail.canResolve && jobDetail.isVideoDisc && (job.looks_episodic || job.media_type === 'tv') && !job.has_series}
					<div class="job-detail-suggestion">
						<Alert tone="info" title="No show id yet" data-testid="no-show-id-note">
							<p class="alert-body">
								Without a search result ARM has no show id, so episodes can't be matched automatically.
							</p>
						</Alert>
					</div>
				{/if}

				<!-- Why the job failed (a scan failure, or an ISO / folder with no titles). -->
				{#if failureReasonOf(job)}
					{@const failureReason = failureReasonOf(job)}
					<Alert tone="danger" title="Failed" role="alert" data-testid="job-failure-reason">
						<p class="alert-body">{failureReason}</p>
					</Alert>
				{/if}

				<!-- Poster + the facts in three columns -->
				<div class="fact-columns" data-disc-type={job.disc_type}>
					{#if jobPoster(job)}
						<PosterImage url={jobPoster(job)} alt={job.title ?? 'Poster'} class="fact-columns-poster" />
					{:else}
						<div class="fact-columns-poster fact-columns-poster-empty">No poster yet</div>
					{/if}
					<JobFactsGrid
						groups={factGroups}
						canEdit={$isAdmin && jobDetail.canResolve}
						onsave={saveFact}
						ontextsave={(field, raw) => jobDetail.saveCdField({ field }, raw)}
					/>
				</div>

				<!-- The review facts: match, episodes, session, versions and the rip plan. -->
				<div class="job-detail-panel-content">
					<JobReviewFacts
						{job}
						{jobMeta}
						{tracks}
						{gate}
						sessionName={appliedSessionName(
							parkedSessionNames(job, sessionNames),
							jobMeta.pending_session_id,
							sessionNames
						)}
						canEdit={$isAdmin}
						matching={matching.active}
						onsearch={panels.openSearch}
						onchangesession={() => (showApply = true)}
						onsetversions={(one) => actions.setVersions(job, one)}
						onsetripmethod={(method) => actions.setRipMethod(job, method)}
					/>
				</div>
			</div>

			<!-- Lifecycle widget: visual stage progression below the header, above the tabs -->
			<div class="job-detail-lifecycle-card">
				<!-- The rail and the panel read one job, so they count the same titles. -->
				<StageRail job={railJob} size="md" readout={false}>
					{#snippet children(view)}
						<JobNowPanel job={railJob} {tracks} {view} />
					{/snippet}
				</StageRail>
			</div>

			<!-- One tab bar and the panel it controls -->
			<section class="tab-frame">
				<JobTabs {job} {panels} />
				<div class="tab-panel stack" role="tabpanel" id={JOB_TABPANEL_ID} aria-labelledby={jobTabId(tab)}>
					{#if tab === 'title'}
						<div>
							{#if jobDetail.isCdDisc}
								<MusicSearch {job} discTracks={tracks} onapply={handleMusicApply} />
							{:else}
								{@render titleSearch(job)}
							{/if}
						</div>
					{:else if tab === 'episodes'}
						<div>
							<EpisodeMatchPanel
								bind:this={episodePanel}
								{job}
								{tracks}
								matching={matching.active}
								onchanged={() => jobDetail.load()}
								onsearchseries={panels.searchSeries}
							/>
						</div>
					{:else if tab === 'disc'}
						<!-- A CD not yet read into tracks lists its songs; every other disc, or a CD with no songs, shows its titles. -->
						{#if tracks.length === 0 && jobDetail.isCdDisc && jobDetail.musicTracks.length > 0}
							<JobMusicTracklist
								tracks={jobDetail.musicTracks}
								canEdit={$isAdmin && jobDetail.canResolve}
								onsave={saveSong}
							/>
						{:else}
							<JobTracksTable
								{job}
								{gate}
								{tracks}
								scanTitles={(job.metadata_json?.scan_result as ScanResult | undefined)?.titles ?? []}
								titlesPending={d.titles_read?.state === 'pending'}
								previewByTrack={jobDetail.previewByTrack}
								onexcludedchange={jobDetail.setExcluded}
								excludeError={jobDetail.excludeError}
								unrouted={jobDetail.previewUnrouted}
								ontitleapplied={() => jobDetail.load()}
								musicTracks={jobDetail.musicTracks}
								canEditSongs={$isAdmin && jobDetail.canResolve}
								onsongsave={saveSong}
								onstageretried={() => jobDetail.load()}
								onripcancelled={() => jobDetail.load()}
								ontrackedited={() => jobDetail.load()}
							/>
						{/if}
					{:else if tab === 'metadata'}
						<!-- Disc fingerprints (read-only), then the full metadata_json as a JSON tree -->
						{#if d.fingerprints && d.fingerprints.length > 0}
							<JobFingerprints fingerprints={d.fingerprints} />
						{/if}
						{#if jobDetail.rawMetadataPairs.length > 0}
							<JobRawMetadata pairs={jobDetail.rawMetadataPairs} open />
						{:else if !d.fingerprints?.length}
							<p class="panel-hint">No metadata yet</p>
						{/if}
					{/if}
					<!-- Live, per-service job log (backend + ripper + transcode aggregated). Kept mounted once
					     shown, hidden under the other tabs, so the stream and its lines survive a tab switch. -->
					{#if panels.logShown}
						<div hidden={tab !== 'log'}>
							{#key job.id}
								<JobLogPanel jobId={job.id} {job} defaultOpen visible={tab === 'log'} />
							{/key}
						</div>
					{/if}
				</div>
			</section>
		</div>

		{#if showApply}
			<ApplySessionDialog
				{job}
				{tracks}
				onclose={() => (showApply = false)}
				onapplied={handleApplied}
				onopenepisodes={jobDetail.isVideoDisc && job.media_type === 'tv'
					? () => panels.openSearch('episodes')
					: undefined}
			/>
		{/if}
	{/snippet}
</LoadState>

<style>
	.job-detail-breadcrumb {
		font-size: 0.875rem;
		line-height: 1.25rem;
		color: var(--color-text-muted);
	}
	.job-detail-breadcrumb-link {
		color: var(--color-primary-text);
	}
	.job-detail-breadcrumb-link:hover {
		text-decoration: underline;
	}
	.job-detail-breadcrumb-sep {
		color: var(--color-text-faint);
	}
	.job-detail-breadcrumb-current {
		color: var(--color-text-muted);
	}
	.job-detail-action-note {
		border: 1px solid var(--color-border-strong);
		border-radius: var(--radius-lg);
		background: var(--color-primary-tint-1);
		padding: 0.5rem 1rem;
		font-size: 0.875rem;
		line-height: 1.25rem;
		color: var(--color-primary-text);
	}
	/* One inset for every block in the card (title row, status bar, notice, facts), and even gaps around the
	   previously-ripped notice. */
	.job-detail-header-card {
		--card-inset: 1.25rem;
		overflow: hidden;
		border: 1px solid var(--color-border);
		border-radius: var(--radius-lg);
		background: var(--color-surface);
		box-shadow: var(--shadow-1);
	}
	.job-detail-suggestion {
		border-bottom: 1px solid var(--color-border);
		padding: 0.75rem 1.25rem;
	}
	.job-detail-panel-content {
		padding: 1.25rem;
	}
	.job-detail-lifecycle-card {
		border: 1px solid var(--color-border);
		border-radius: var(--radius-lg);
		background: var(--color-surface);
		padding: 0.875rem 1rem;
		box-shadow: var(--shadow-1);
	}
</style>
