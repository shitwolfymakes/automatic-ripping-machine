<script lang="ts">
	import type { JobView, RipMethod, RipPlanView } from '$lib/types/api.gen';
	import type { JobMetadata } from '$lib/jobs/metadata';
	import { METHOD_OPTIONS, modeReason } from '$lib/jobs/rip-mode';
	import { ripCountText } from '$lib/jobs/title-class';
	import SegmentedSwitch from '$lib/components/shared/SegmentedSwitch.svelte';

	import RipModeBadge from '$lib/components/jobs/RipModeBadge.svelte';

	interface Props {
		job: JobView;
		jobMeta: JobMetadata;
		/** The job's plan: what Start would rip. */
		plan: RipPlanView;
		/** Offers to set how this disc rips. */
		canEdit?: boolean;
		/** Called with the method for this disc, or null to follow the settings again. */
		onsetripmethod?: (method: RipMethod | null) => void;
	}

	let { job, jobMeta, plan, canEdit = false, onsetripmethod }: Props = $props();

	let changing = $state(false);
	let ripLine = $derived(ripCountText(plan));
	let overridden = $derived(jobMeta.rip_method_overridden === true);
	let reason = $derived(modeReason(plan, overridden));
</script>

<div class="disc-review-widget-row" data-testid="rip-row">
	<dt>Rip</dt>
	<dd class="rip-plan-fact">
		<RipModeBadge {job} />
		<span class="disc-review-widget-value" title={ripLine}>{ripLine}</span>
		<span class="disc-review-widget-muted" data-testid="rip-reason" title={reason}>{reason}</span>
		{#if canEdit}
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
						value={plan.method}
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
