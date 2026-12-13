<script lang="ts">
	import { ripPlanWarning, type RipPlanSummary } from '$lib/jobs/rip-plan';

	interface Props {
		/** The rip plan, or null when the card shows none. */
		plan: RipPlanSummary | null;
	}

	let { plan }: Props = $props();

	// A whole-disc read still writes the unticked titles: said under the facts so it shows whichever section is open.
	let warning = $derived(plan ? ripPlanWarning(plan) : null);
</script>

{#if warning}
	<p class="alert alert-warning" data-testid="rip-warning">{warning}</p>
{/if}
