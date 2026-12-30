<script lang="ts">
	import type { JobView, TrackView } from '$lib/types/api.gen';
	import { ripCountText } from '$lib/jobs/title-class';
	import { groupTitles, titleSummary } from '$lib/jobs/title-groups';

	import RipModeBadge from '$lib/components/jobs/RipModeBadge.svelte';

	interface Props {
		job: JobView;
		/** The job's tracks: the row counts the titles that will rip. */
		tracks: TrackView[];
	}

	let { job, tracks }: Props = $props();

	let ripLine = $derived(ripCountText(titleSummary(groupTitles(tracks)), job));
</script>

<div class="disc-review-widget-row" data-testid="rip-row">
	<dt>Rip</dt>
	<dd>
		<RipModeBadge {job} />
		<span class="disc-review-widget-value" title={ripLine}>{ripLine}</span>
	</dd>
</div>
