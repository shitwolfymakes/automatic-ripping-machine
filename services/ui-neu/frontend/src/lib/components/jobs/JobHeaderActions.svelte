<script lang="ts">
	import JobActions from '$lib/components/jobs/JobActions.svelte';
	import ReviewStartButtons from '$lib/components/shared/ReviewStartButtons.svelte';
	import MediaTypeSwitch from '$lib/components/episodes/MediaTypeSwitch.svelte';
	import { isAdmin } from '$lib/stores/auth';
	import type { JobDetail } from '$lib/stores/job-detail.svelte';
	import type { DiscReviewJobActions } from '$lib/stores/disc-review-job-actions.svelte';
	import type { ReviewGate } from '$lib/jobs/review-gate';
	import { previouslyRippedJobId } from '$lib/jobs/review';
	import { isWorking } from '$lib/jobs/status-groups';
	import type { ReviewBannerAction } from '$lib/jobs/review-card';
	import type { JobView } from '$lib/types/api.gen';

	// The two types the switch offers (a narrower set than the API's MediaType).
	type MediaType = 'movie' | 'tv';

	interface Props {
		job: JobView;
		jobDetail: JobDetail;
		/** The review gate: whether the rip can start, and whether the rip is done. */
		gate: ReviewGate;
		/** Starts the rip, retries the title read and copies the whole disc. */
		actions: DiscReviewJobActions;
		/** The buttons the review banner carries (Start, Abandon, Apply session); the heading leaves them out. */
		bannerActions?: ReviewBannerAction[];
		onmediatypechanged: (type: MediaType) => void;
		onapply: () => void;
		ondelete: () => void;
	}

	let { job, jobDetail, gate, actions, bannerActions = [], onmediatypechanged, onapply, ondelete }: Props = $props();

	let previouslyRipped = $derived(gate.isReviewGate && !!previouslyRippedJobId(job));
	let inBanner = $derived((action: ReviewBannerAction) => bannerActions.includes(action));
</script>

<div class="flex flex-wrap items-center gap-2 ml-auto">
	<!-- The type is part of the identity, which is edited in place on the page; it locks while the disc rips or a transcode runs. -->
	{#if jobDetail.isVideoDisc && $isAdmin && !isWorking(job)}
		<MediaTypeSwitch {job} handSetCount={jobDetail.handSetCount} onchanged={onmediatypechanged} size="md" />
	{/if}
	{#if !inBanner('start')}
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
	{/if}
	<!-- Before the rip the session is changed from the facts' Session row. -->
	{#if gate.isPostRip && jobDetail.canApply && $isAdmin && !inBanner('apply-session')}
		<button type="button" data-testid="apply-open" onclick={onapply} class="btn btn-sm btn-primary">
			Apply session & transcode
		</button>
	{/if}
	{#if $isAdmin}
		<JobActions {job} hideAbandon={inBanner('abandon')} onaction={jobDetail.load} {ondelete} />
	{/if}
</div>
