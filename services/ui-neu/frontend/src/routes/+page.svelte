<script lang="ts">
	import Alert from '$lib/components/shared/Alert.svelte';
	import { plural } from '$lib/utils/plural';
	import SetupChecklistCard from '$lib/components/setup/SetupChecklistCard.svelte';
	import { onMount } from 'svelte';
	import { DashboardJobs } from '$lib/stores/dashboard-jobs.svelte';
	import DiscReviewWidget from '$lib/components/dashboard/DiscReviewWidget.svelte';
	import ActiveJobRow from '$lib/components/dashboard/ActiveJobRow.svelte';
	import IsoPreparingRow from '$lib/components/dashboard/IsoPreparingRow.svelte';
	import { wsClient } from '$lib/api/ws';
	import TranscodeCard from '$lib/components/dashboard/TranscodeCard.svelte';
	import DashboardSection from '$lib/components/dashboard/DashboardSection.svelte';
	import AllJobsPanel from '$lib/components/dashboard/AllJobsPanel.svelte';
	import EmptyDashboardPanel from '$lib/components/dashboard/EmptyDashboardPanel.svelte';
	import { fadeIn } from '$lib/ui/transitions';
	import { fade } from 'svelte/transition';
	import { groupActiveJobs } from '$lib/dashboard/groups';
	import { driveSummary } from '$lib/drives/summary';
	import { transcoderEnabled } from '$lib/stores/config';
	import { dashboard } from '$lib/stores/dashboard';
	import { startRipperEvents, onRipperEvent } from '$lib/stores/ripper-events.svelte';
	import HoldUntil from '$lib/components/shared/HoldUntil.svelte';
	import { pauseBannerText } from '$lib/layout/ripping-toggle';
	import { isGuest } from '$lib/stores/auth';

	// --- Dashboard state ---
	// The page reads the dashboard store the layout already polls every 5 s,
	// so it shows the same data as the header (the Paused banner follows the
	// header switch at once) and does not fetch the same endpoints a second
	// time. Navigating back paints the last-known data straight away.
	const dashInitialized = dashboard.initialized;
	const dashError = dashboard.error;
	const dash = $derived($dashboard);
	// Loading until the first read lands or fails.
	const dashLoading = $derived(!$dashInitialized && $dashError === null);
	const pauseBanner = $derived(pauseBannerText(dash.hold_for_review));

	let dismissedJobIds = $state(new Set<string>());
	let activeJobs = $derived(dash.active_jobs ?? []);

	let preparingRips = $derived(dash.preparing ?? []);
	const groups = $derived(groupActiveJobs(activeJobs, dismissedJobIds));
	let scanningJobs = $derived(groups.scanning);
	let waitingJobs = $derived(groups.waiting);
	let nonWaitingActiveJobs = $derived(groups.ripping);
	let finishingJobs = $derived(groups.finishing);

	function dismissJob(jobId: string) {
		dismissedJobIds = new Set([...dismissedJobIds, jobId]);
	}

	// A card's action or a ripper event: fetch now rather than at the next tick.
	const refreshDashboard = () => dashboard.refresh();

	// --- Jobs section state ---
	const jobsList = new DashboardJobs();
	// Nothing in flight anywhere on the dashboard: show the idle panel.
	const idle = $derived(
		[preparingRips, scanningJobs, waitingJobs, nonWaitingActiveJobs, finishingJobs, dash.active_transcodes].every(
			(list) => list.length === 0
		)
	);

	onMount(() => {
		let stopped = false;
		wsClient.start();
		// Instant status: any ripper.events burst -> immediate refresh of both
		// surfaces (sections/cards AND the jobs table). Polls below stay as
		// reconciliation. Unregister only our listener on unmount — the topic
		// subscription is shared with the job detail page.
		startRipperEvents();
		const offRipperEvents = onRipperEvent(() => {
			refreshDashboard();
			jobsList.load();
		});

		function poll(fn: () => Promise<void>, intervalMs: number) {
			(async () => {
				while (!stopped) {
					await fn();
					await new Promise((r) => setTimeout(r, intervalMs));
				}
			})();
		}

		// The store polls on its own; fetch once now so arriving here is fresh
		// (unless the layout's first fetch is still running).
		dashboard.refreshIfIdle();
		poll(jobsList.load, 10000);
		return () => {
			stopped = true;
			offRipperEvents();
		};
	});
</script>

<svelte:head>
	<title>ARM - Dashboard</title>
</svelte:head>

<div class="stack-lg stack">
	<div class="flex flex-wrap items-center justify-between gap-3">
		<h1 class="page-title">Dashboard</h1>
		<SetupChecklistCard />
	</div>

	<!-- Everything below waits for the first dashboard load and then appears
	     as one block. Rendering All Jobs earlier puts it at the top, and the
	     sections or idle panel arriving above it would push it down. -->
	<HoldUntil ready={!dashLoading}>
		<div class="stack-lg stack" in:fade={fadeIn}>
			<!-- Global pause banner -->
			{#if !dash.ripping_enabled}
				<Alert tone="warning" icon="pause-circle" title={pauseBanner.title} class="dashboard-pause-banner">
					<span class="alert-body">{pauseBanner.body}</span>
					{#if dash.hold_for_review && !$isGuest}
						<a href="/settings#Ripping/auto_rip_on_insert">Set to automatic</a>
					{/if}
				</Alert>
			{/if}

			<!-- API error (backend unreachable) -->
			{#if $dashError}
				<Alert tone="danger">Failed to reach backend: {$dashError}</Alert>
			{/if}

			<!-- Disc review (waiting jobs) -->
			<DashboardSection
				items={waitingJobs}
				key={(job) => job.id}
				accent="var(--color-primary)"
				emphasis
				listClass="grid grid-cols-1 gap-4"
				label="WAITING FOR REVIEW - {waitingJobs.length} DISC{waitingJobs.length > 1 ? 'S' : ''}"
			>
				{#snippet row(job)}
					<DiscReviewWidget
						{job}
						drive={driveSummary(dash.drives, job.drive_id)}
						paused={!dash.ripping_enabled}
						manualWaitSeconds={dash.review_wait_seconds}
						onrefresh={refreshDashboard}
						ondismiss={() => dismissJob(job.id)}
					/>
				{/snippet}
			</DashboardSection>

			<!-- Preparing: ISO rips scanning / unpacking their image, no job yet -->
			<DashboardSection
				items={preparingRips}
				key={(prepare) => prepare.drive_id}
				accent="var(--color-accent-4)"
				label="PREPARING - {preparingRips.length} {plural(preparingRips.length, 'ISO', 'ISOS')}"
			>
				{#snippet row(prepare)}
					<IsoPreparingRow {prepare} />
				{/snippet}
			</DashboardSection>

			<!-- Scanning -->
			<DashboardSection
				items={scanningJobs}
				key={(job) => job.id}
				accent="var(--color-accent-4)"
				label="SCANNING - {scanningJobs.length} {plural(scanningJobs.length, 'DISC', 'DISCS')}"
			>
				{#snippet row(job)}
					<ActiveJobRow {job} drive={driveSummary(dash.drives, job.drive_id)} onrefresh={refreshDashboard} />
				{/snippet}
			</DashboardSection>

			<!-- Active rips -->
			<DashboardSection
				items={nonWaitingActiveJobs}
				key={(job) => job.id}
				accent="var(--color-primary)"
				label="ACTIVE RIPS - {nonWaitingActiveJobs.length} IN PROGRESS"
			>
				{#snippet row(job)}
					<ActiveJobRow {job} drive={driveSummary(dash.drives, job.drive_id)} onrefresh={refreshDashboard} />
				{/snippet}
			</DashboardSection>

			<!-- Finishing (identified / ripped / ripped_partial) -->
			<DashboardSection
				items={finishingJobs}
				key={(job) => job.id}
				accent="var(--color-accent-1)"
				label="FINISHING - {finishingJobs.length} {plural(finishingJobs.length, 'JOB', 'JOBS')}"
			>
				{#snippet row(job)}
					<ActiveJobRow {job} onrefresh={refreshDashboard} />
				{/snippet}
			</DashboardSection>

			<!-- Active transcodes -->
			<DashboardSection
				items={$transcoderEnabled ? dash.active_transcodes : []}
				key={(tc) => tc.id}
				accent="var(--color-primary)"
				label="TRANSCODING - {dash.active_transcodes.length} ACTIVE"
			>
				{#snippet row(tc)}
					<TranscodeCard job={tc} onrefresh={refreshDashboard} />
				{/snippet}
			</DashboardSection>

			<!-- Idle state -->
			{#if idle}
				<div in:fade={fadeIn}>
					<EmptyDashboardPanel
						drivesOnline={dash.drives_online}
						armOnline={dash.arm_online}
						transcoderOnline={dash.transcoder_online}
					/>
				</div>
			{/if}

			<AllJobsPanel jobs={jobsList} />
		</div>
	</HoldUntil>
</div>

<style>
	/* One row, as mocked: the title, the body in the small size and the action at the far edge, the
	   icon centred on the line. */
	/* :global: set on Alert through its class prop */
	:global(.dashboard-pause-banner) {
		align-items: center;
		padding: 0.375rem 0.75rem;
	}
	/* :global: the Alert's content box, laid out as a row */
	:global(.dashboard-pause-banner .alert-content) {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		column-gap: 0.5rem;
	}
	/* :global: the body span inside the Alert, small and on the same line */
	:global(.dashboard-pause-banner .alert-body) {
		margin-top: 0;
		font-size: 0.75rem;
	}
	/* :global: the action link inside the Alert, pushed to the far edge */
	:global(.dashboard-pause-banner a) {
		margin-inline-start: auto;
		font-size: 0.75rem;
	}
</style>
