<script lang="ts">
	import type { JobView, RipMethod, TrackView } from '$lib/types/api.gen';
	import type { JobMetadata } from '$lib/jobs/metadata';
	import { METHOD_OPTIONS, modeReason } from '$lib/jobs/rip-mode';
	import { ripCountText } from '$lib/jobs/title-class';
	import { groupTitles, titleSummary } from '$lib/jobs/title-groups';
	import SegmentedSwitch from '$lib/components/shared/SegmentedSwitch.svelte';

	import RipModeBadge from '../RipModeBadge.svelte';

	interface Props {
		job: JobView;
		jobMeta: JobMetadata;
		/** The job's tracks: the row counts the titles that will rip. */
		tracks: TrackView[];
		/** Offers to set how this disc rips. */
		canEdit?: boolean;
		/** Called with the method for this disc, or null to follow the settings again. */
		onsetripmethod?: (method: RipMethod | null) => void;
	}

	let { job, jobMeta, tracks, canEdit = false, onsetripmethod }: Props = $props();

	let changing = $state(false);
	let ripLine = $derived(ripCountText(titleSummary(groupTitles(tracks)), job));
	let overridden = $derived(jobMeta.rip_method_overridden === true);
	let reason = $derived(job.rip_plan ? modeReason(job.rip_plan, overridden) : null);
</script>

<div class="disc-review-widget-row" data-testid="rip-row">
	<dt>Rip</dt>
	<dd class="rip-plan-fact">
		<RipModeBadge {job} />
		<span class="disc-review-widget-value" title={ripLine}>{ripLine}</span>
		{#if reason}<span class="disc-review-widget-muted" data-testid="rip-reason" title={reason}>{reason}</span>{/if}
		{#if canEdit && job.rip_plan}
			<button
				type="button"
				class="disc-review-widget-link shrink-0"
				aria-label={changing ? 'Done changing how this disc rips' : 'Change how this disc rips'}
				aria-expanded={changing}
				onclick={() => (changing = !changing)}>{changing ? 'Done' : 'Change'}</button
			>
			{#if changing}
				<div class="rip-plan-fact-change">
					<SegmentedSwitch
						label="How this disc rips"
						options={METHOD_OPTIONS}
						value={job.rip_plan.method}
						onchange={(v) => onsetripmethod?.(v as RipMethod)}
					/>
					{#if overridden}
						<button type="button" class="disc-review-widget-link" onclick={() => onsetripmethod?.(null)}
							>Use the settings</button
						>
					{/if}
				</div>
			{/if}
		{/if}
	</dd>
</div>

<style>
	.rip-plan-fact {
		flex-wrap: wrap;
	}
	/* The choice takes its own line under the plan it changes. */
	.rip-plan-fact-change {
		display: flex;
		flex: 1 0 100%;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem;
	}
</style>
