<script lang="ts">
	import type { TrackView } from '$lib/types/api.gen';
	import { ripCountText } from '$lib/jobs/title-class';
	import { groupTitles, titleSummary } from '$lib/jobs/title-groups';

	interface Props {
		/** The job's tracks: the row counts the titles that will rip. */
		tracks: TrackView[];
	}

	let { tracks }: Props = $props();

	let ripLine = $derived(ripCountText(titleSummary(groupTitles(tracks))));
</script>

<div class="disc-review-widget-row" data-testid="rip-row">
	<dt>Rip</dt>
	<dd>
		<span class="disc-review-widget-value" title={ripLine}>{ripLine}</span>
	</dd>
</div>
