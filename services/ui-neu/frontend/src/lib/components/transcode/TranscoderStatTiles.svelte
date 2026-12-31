<script lang="ts">
	import type { TranscodeStatsView } from '$lib/types/api.gen';
	import { taskCount } from '$lib/transcode/stats';

	interface Props {
		stats: TranscodeStatsView;
	}

	let { stats }: Props = $props();
</script>

<div class="grid grid-cols-2 gap-4 lg:grid-cols-5">
	<div class="stat transcoder-page-stat">
		<p class="stat-label">Queued</p>
		<p class="stat-value transcoder-page-stat-value">{taskCount(stats, 'queued')}</p>
	</div>
	<div class="stat stat-processing transcoder-page-stat">
		<p class="stat-label">In Progress</p>
		<p class="stat-value transcoder-page-stat-value">{taskCount(stats, 'in_progress')}</p>
	</div>
	<div class="stat stat-success transcoder-page-stat">
		<p class="stat-label">Done</p>
		<p class="stat-value transcoder-page-stat-value">{taskCount(stats, 'done')}</p>
	</div>
	<div class="stat stat-danger transcoder-page-stat">
		<p class="stat-label">Failed</p>
		<p class="stat-value transcoder-page-stat-value">{taskCount(stats, 'failed')}</p>
	</div>
	<div class="stat stat-muted transcoder-page-stat">
		<p class="stat-label">Total</p>
		<p class="stat-value transcoder-page-stat-value">{stats.total_tasks}</p>
	</div>
</div>

<style>
	/* the stat cards are text-3xl (1.875rem/2.25rem), taller than
	   stat's own 1.5rem/2rem default (tuned for StatStrip) */
	.transcoder-page-stat-value {
		font-size: 1.875rem;
		line-height: 2.25rem;
	}
</style>
