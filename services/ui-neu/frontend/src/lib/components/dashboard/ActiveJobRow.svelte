<script lang="ts">
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import { errorMessage } from '$lib/utils/errors';
	import type { JobView } from '$lib/types/api.gen';
	import StatusBadge from '../shared/StatusBadge.svelte';
	import LiveProgressLine from '../jobs/LiveProgressLine.svelte';
	import ActiveJobRowDetails from './active-job-row/ActiveJobRowDetails.svelte';
	import { statusAccentVar } from '$lib/jobs/status-format';
	import { getVideoTypeConfig, discTypeLabel } from '$lib/jobs/type';
	import { effectiveJobStatus } from '$lib/jobs/status';
	import { isInProgress } from '$lib/jobs/status-groups';
	import DiscTypeIcon from '../shared/DiscTypeIcon.svelte';
	import PosterImage from '../shared/PosterImage.svelte';
	import { jobPoster } from '$lib/match/poster';
	import SkeletonCard from '../shared/SkeletonCard.svelte';
	import IsoSourceChip from '../drives/IsoSourceChip.svelte';
	import { jobLive } from '$lib/stores/job-live.svelte';
	import { progressSample } from '$lib/jobs/progress';
	import { slide } from 'svelte/transition';
	import { isAdmin } from '$lib/stores/auth';
	import { cancelIsoRip } from '$lib/api/iso';
	import { abandonJob, cancelJobTranscodes } from '$lib/api/jobs';
	import ConfirmDialog from '../shared/ConfirmDialog.svelte';
	import { addToast } from '$lib/stores/toast.svelte';
	import type { DriveSummary } from '$lib/api/dashboard';
	import { liveSource } from '$lib/drives/summary';

	interface Props {
		job?: JobView;
		/** The dashboard record for this job's drive. */
		drive?: DriveSummary | null;
		/** Called after a cancel lands, so the dashboard refetches at once. */
		onrefresh?: () => void;
	}

	let { job, drive = null, onrefresh }: Props = $props();
	// Set while a virtual drive is reading its ISO or folder: the row shows
	// the source chip and the admin Cancel.
	let isoDrive = $derived(liveSource(drive));

	// Re-watch exactly when the id or status changes, not on other field updates.
	let watchId = $derived(job?.id);
	let watchStatus = $derived(job?.status);
	$effect(() => {
		const id = watchId;
		const status = watchStatus;
		if (id === undefined || status === undefined) return;
		return jobLive.watch({ id, status });
	});

	// The row's one cancel in flight (ISO, rip or transcode): the buttons share the busy flag.
	let cancelling = $state(false);

	// Runs one cancel: the busy flag, the refetch on success and the error toast. The card stays on a
	// failure; the toast tells the operator why (e.g. 409 once the rip ended).
	async function runCancel(send: () => Promise<unknown>) {
		cancelling = true;
		try {
			await send();
			onrefresh?.();
		} catch (e) {
			addToast({ tone: 'error', title: 'Cancel failed', body: errorMessage(e, 'Unknown error') });
		} finally {
			cancelling = false;
		}
	}

	function handleCancelIso() {
		const driveId = job?.drive_id;
		if (!driveId) return;
		return runCancel(() => cancelIsoRip(driveId, null));
	}

	// The cancel waiting on its confirm dialog.
	let confirming = $state<'rip' | 'transcode' | null>(null);

	function handleCancelJob(id: string, kind: 'rip' | 'transcode') {
		confirming = null;
		return runCancel(() => (kind === 'rip' ? abandonJob(id, null) : cancelJobTranscodes(id)));
	}

	let expanded = $state(false);

	let typeConfig = $derived(getVideoTypeConfig(null, job?.disc_type ?? null));
	let accentVar = $derived(statusAccentVar(job?.status));

	function toggle(e: MouseEvent) {
		// Don't toggle when clicking links/buttons inside
		if ((e.target as HTMLElement).closest('a, button:not(.row-toggle)')) return;
		expanded = !expanded;
	}
</script>

{#if !job}
	<SkeletonCard lines={3} />
{:else}
	{@const live = jobLive.get(job.id)}
	<!-- The progress row shows while the job is in progress: live minus the
	     idle post-rip statuses, so a transcoding job shows it and a terminal
	     one does not. -->
	{@const active = isInProgress(job)}
	{@const sample = progressSample(job, live)}
	{@const ripped = job.rip_progress?.tracks_done ?? 0}
	{@const total = job.rip_progress?.tracks_total ?? 0}
	{@const canCancelRip = !isoDrive && job.status === 'ripping' && job.actions.can_abandon}
	{@const canCancelTranscode = job.actions.can_cancel_transcode}
	<!-- svelte-ignore a11y_click_events_have_key_events -->
	<div
		class="card card-status job-active-row"
		data-status={effectiveJobStatus(job)}
		data-source={isoDrive ? 'iso' : undefined}
		style:--jt-accent={typeConfig.accent}
		onclick={toggle}
		role="button"
		tabindex="0"
	>
		<!-- Collapsed row -->
		<div class="job-active-row-collapsed" data-inactive={!active}>
			<div class="flex items-center gap-3">
				<!-- Poster thumbnail -->
				<PosterImage
					url={jobPoster(job)}
					alt=""
					class="job-active-row-poster {job.disc_type === 'cd' ? 'job-active-row-poster-square' : ''}"
				/>

				<!-- Title -->
				<h3 class="min-w-0 flex-shrink truncate job-active-row-title">
					{job.title || 'Untitled'}
				</h3>

				<!-- Year -->
				{#if job.year}
					<span class="shrink-0 job-active-row-meta">{job.year}</span>
				{/if}

				<!-- ISO source chip (replaces the absent drive pill for a virtual drive) -->
				{#if isoDrive}
					<span class="shrink-0">
						<IsoSourceChip name={isoDrive.name} kind={isoDrive.source} />
					</span>
				{/if}

				<!-- Status badge -->
				<div class="shrink-0 flex items-center gap-1.5">
					<StatusBadge status={effectiveJobStatus(job)} />
				</div>

				<!-- Type + disc badges -->
				<div class="hidden sm:flex shrink-0 items-center gap-1.5">
					<span
						class="job-active-row-type-pill"
						style:--jt-bg={typeConfig.badgeBg}
						style:--jt-text={typeConfig.badgeText}>{typeConfig.label}</span
					>
					{#if job.disc_type}
						<span class="inline-flex items-center gap-0.5 job-active-row-disc-pill">
							<DiscTypeIcon disctype={job.disc_type} size="h-3 w-3" decorative />
							{discTypeLabel(job.disc_type)}
						</span>
					{/if}
				</div>

				<!-- Spacer -->
				<span class="flex-1"></span>

				<!-- Track counts -->
				{#if active && total > 0}
					<span class="shrink-0 job-active-row-meta">
						{ripped}/{total}
					</span>
				{/if}

				<!-- Details -->
				<a href="/jobs/{job.id}" class="shrink-0 job-active-row-details">Details</a>

				<!-- ISO rip: admin-only Cancel (removes the virtual drive too) -->
				{#if isoDrive && $isAdmin}
					<button
						type="button"
						onclick={handleCancelIso}
						disabled={cancelling}
						class="btn btn-danger btn-sm shrink-0"
						title="Cancel the rip and remove the virtual drive"
					>
						{cancelling ? 'Cancelling...' : 'Cancel'}
					</button>
				{/if}

				{#if $isAdmin && canCancelRip}
					<button
						type="button"
						onclick={() => (confirming = 'rip')}
						disabled={cancelling}
						class="btn btn-danger btn-sm shrink-0"
					>
						{cancelling ? 'Cancelling...' : 'Cancel rip'}
					</button>
				{/if}
				{#if $isAdmin && canCancelTranscode}
					<button
						type="button"
						onclick={() => (confirming = 'transcode')}
						disabled={cancelling}
						class="btn btn-danger btn-sm shrink-0"
					>
						{cancelling ? 'Cancelling...' : 'Cancel transcode'}
					</button>
				{/if}

				<!-- Expand chevron -->
				<button
					type="button"
					class="row-toggle shrink-0 job-active-row-chevron-btn"
					aria-expanded={expanded}
					title={expanded ? 'Collapse' : 'Expand'}
				>
					<Glyph name="chevron-down" class="h-4 w-4 job-active-row-chevron" />
				</button>
			</div>
		</div>

		<!-- Progress row: own line below a divider, indented under content -->
		{#if active}
			<div class="job-active-row-progress">
				{#if sample?.pct != null}
					<LiveProgressLine {sample} colorVar={accentVar} />
				{:else}
					<!-- No figure yet (scanning, waiting on the operator, or a rip
					     before its first report): an indeterminate bar, not a
					     promise that a report is on its way. data-indeterminate is
					     the progress vocabulary's state hook. -->
					<div data-indeterminate="true" class="job-active-row-indeterminate-track">
						<div class="job-active-row-indeterminate-fill" style:--jt-progress-color={accentVar}></div>
					</div>
				{/if}
			</div>
		{/if}

		<!-- Expanded detail -->
		{#if expanded}
			<div transition:slide={{ duration: 200 }} class="job-active-row-expanded">
				<ActiveJobRowDetails {job} {typeConfig} />
			</div>
		{/if}
	</div>
{/if}

{#if confirming && job}
	{@const kind = confirming}
	<ConfirmDialog
		open
		title={kind === 'rip' ? 'Cancel rip' : 'Cancel transcode'}
		message={kind === 'rip'
			? `Cancel the rip of "${job.title || job.id}"?`
			: `Cancel the transcodes of job "${job.title || job.id}"?`}
		confirmLabel={kind === 'rip' ? 'Cancel rip' : 'Cancel transcode'}
		variant="danger"
		onconfirm={() => handleCancelJob(job.id, kind)}
		oncancel={() => (confirming = null)}
	/>
{/if}

<style>
	/* card-status colours its accent stripe from data-status (job/drive/
	   transcode statuses); this row's left accent is the video-type hue instead, a different axis, so
	   this overrides the accent colour. */
	.job-active-row {
		border-left-color: var(--jt-accent);
		cursor: pointer;
	}
	.job-active-row-collapsed {
		cursor: pointer;
		padding: 0.625rem 1rem 0;
	}
	.job-active-row-collapsed[data-inactive='true'] {
		padding-bottom: 0.625rem;
	}
	/* :global: forwarded through PosterImage's class prop */
	:global(.job-active-row-poster) {
		height: 2.5rem;
		width: 1.75rem;
		flex-shrink: 0;
		border-radius: var(--radius-sm);
		object-fit: cover;
	}
	/* :global: forwarded through PosterImage's class prop */
	:global(.job-active-row-poster-square) {
		width: 2.5rem;
	}
	.job-active-row-title {
		font-size: 0.875rem;
		line-height: 1.25rem;
		font-weight: 600;
		color: var(--color-text);
	}
	.job-active-row-meta {
		font-size: 0.75rem;
		line-height: 1rem;
		color: var(--color-text-muted);
	}
	.job-active-row-type-pill {
		border-radius: var(--radius-sm);
		padding: 0.125rem 0.375rem;
		font-size: 0.75rem;
		line-height: 1rem;
		font-weight: 500;
		background: var(--jt-bg);
		color: var(--jt-text);
		/* the media tag edge: 1px of the tag's own text at 40%, so a pale tag keeps a boundary */
		box-shadow: inset 0 0 0 1px color-mix(in srgb, currentColor 40%, transparent);
	}
	.job-active-row-disc-pill {
		border-radius: var(--radius-sm);
		padding: 0.125rem 0.375rem;
		font-size: 0.75rem;
		line-height: 1rem;
		background: var(--color-primary-tint-2);
	}
	.job-active-row-details {
		border-radius: var(--radius-md);
		border: 1px solid var(--color-border-strong);
		background: var(--color-primary-tint-3);
		padding: 0.375rem 1rem;
		font-size: 0.875rem;
		line-height: 1.25rem;
		font-weight: 500;
		color: var(--color-primary-text);
		transition: background-color var(--motion-fast) var(--ease);
	}
	.job-active-row-details:hover {
		background: color-mix(in srgb, var(--color-primary) 25%, transparent);
	}
	.job-active-row-chevron-btn {
		padding: 0.125rem;
		color: var(--color-text-faint);
		transition: color var(--motion-fast) var(--ease);
	}
	.job-active-row-chevron-btn:hover {
		color: var(--color-text-secondary);
	}
	/* :global: set on Glyph through its class prop */
	:global(.job-active-row-chevron) {
		transition: transform var(--motion-fast) var(--ease);
	}
	/* :global: set on Glyph through its class prop */
	.job-active-row-chevron-btn[aria-expanded='true'] :global(.job-active-row-chevron) {
		transform: rotate(180deg);
	}
	.job-active-row-progress {
		margin-top: 0.5rem;
		border-top: 1px solid var(--color-border);
		padding: 0.625rem 1rem;
	}
	.job-active-row-expanded {
		border-top: 1px solid var(--color-border);
		padding: 0.75rem 1rem;
	}
	.job-active-row-indeterminate-track {
		height: 0.625rem;
		overflow: hidden;
		border-radius: 9999px;
		background: var(--color-primary-tint-3);
	}
	.job-active-row-indeterminate-fill {
		height: 100%;
		width: 33.3333%;
		border-radius: 9999px;
		background: var(--jt-progress-color);
		opacity: 0.6;
		animation: var(--animate-indeterminate);
	}
</style>
