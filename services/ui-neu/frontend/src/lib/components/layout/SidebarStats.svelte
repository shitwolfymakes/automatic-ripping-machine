<script lang="ts">
	// SidebarStats reads from the resources store; BottomStatsBar owns the
	// poll's lifecycle (startResources/stopResources). The panel is drawn only
	// once the first poll has landed ($ready), so it never shows the empty
	// initial snapshot.
	import { resources } from '$lib/stores/resources.svelte';
	import { filesHref, storageBarColor, storageRowLabel, usageBarColor } from '$lib/dashboard/resource-bars';
	import VersionChip from './VersionChip.svelte';
	import { cpuHeat } from '$lib/layout/cpu-heat';

	// The panel is bottom-anchored, so anything arriving late at its foot (the
	// Storage rows with the first poll, the version chip) would shove CPU and
	// Mem upward. It is drawn once the poll has landed, and stays hidden (but
	// laid out) until the version chip's read is over, then fades in.
	const ready = resources.initialized;
	let chipSettled = $state(false);
</script>

{#if $ready}
	<div data-sidebar-stats class="stats-bar-side" data-pending={chipSettled ? undefined : ''}>
		<div class="stack stack-sm">
			<!-- CPU -->
			<div>
				<div class="stats-bar-side-label flex items-center justify-between">
					<span>CPU</span>
					<span class="whitespace-nowrap">
						{$resources.cpu_percent.toFixed(0)}%
						{#if ($resources.cpu_temp ?? 0) > 0}
							<!-- data-cpu-temp is a published hook for schemes (ui-neu-theming.md, section 3). -->
							<span class="stats-bar-side-temp" data-cpu-temp data-heat={cpuHeat(Math.round($resources.cpu_temp ?? 0))}
								>&nbsp;{($resources.cpu_temp ?? 0).toFixed(0)}&deg;C</span
							>
						{/if}
					</span>
				</div>
				<div class="progress progress-sm">
					<div class="progress-track">
						<div
							class="progress-fill"
							data-bar={usageBarColor($resources.cpu_percent, 'cpu')}
							style:--progress="{Math.min(100, $resources.cpu_percent)}%"
						></div>
					</div>
				</div>
			</div>

			<!-- Memory -->
			<div>
				<div class="stats-bar-side-label flex items-center justify-between">
					<span>Mem</span>
					<span>{$resources.memory.used_gb} / {$resources.memory.total_gb} GB</span>
				</div>
				<div class="progress progress-sm">
					<div class="progress-track">
						<div
							class="progress-fill"
							data-bar={usageBarColor($resources.memory.percent, 'mem')}
							style:--progress="{Math.min(100, $resources.memory.percent)}%"
						></div>
					</div>
				</div>
			</div>
		</div>

		<!-- Storage -->
		{#if $resources.storage.length}
			<div class="stack stack-sm stats-bar-side-storage">
				<p class="eyebrow sidebar-stats-heading">Storage</p>
				{#each $resources.storage as s (s.paths[0])}
					<a href={filesHref(s.names[0])} class="stats-bar-side-row">
						<div class="stats-bar-side-label flex items-center justify-between">
							<span>{storageRowLabel(s.names)}</span>
							<span>{s.free_gb} GB free</span>
						</div>
						<div class="progress progress-sm">
							<div class="progress-track">
								<div
									class="progress-fill"
									data-bar={storageBarColor(s.free_gb)}
									style:--progress="{Math.min(100, s.percent)}%"
								></div>
							</div>
						</div>
					</a>
				{/each}
			</div>
		{/if}

		<VersionChip onsettled={() => (chipSettled = true)} />
	</div>
{/if}

<style>
	.stats-bar-side {
		transition: opacity var(--motion-fast) var(--ease);
		font-variant-numeric: tabular-nums;
		border-top: 1px solid var(--color-border);
		padding: 0.75rem;
	}
	.stats-bar-side[data-pending] {
		visibility: hidden;
		opacity: 0;
	}
	.stats-bar-side-label {
		margin-bottom: 0.125rem;
		font-size: 0.6875rem;
		color: var(--color-text-muted);
	}
	/* muted until the CPU runs warm (70 degrees) or hot (85); the accents are fills, not text */
	.stats-bar-side-temp {
		color: var(--color-text-muted);
	}
	.stats-bar-side-temp[data-heat='warm'] {
		color: var(--color-warning-text);
	}
	.stats-bar-side-temp[data-heat='hot'] {
		color: var(--color-danger-text);
	}
	.stats-bar-side-storage {
		margin-top: 0.75rem;
	}
	/* The eyebrow block is 11px/0.12em; this panel heading has always been
	   10px/0.05em, and the extra height shifts the storage rows below it. */
	.sidebar-stats-heading {
		font-size: 10px;
		line-height: 1.5;
		letter-spacing: 0.05em;
		color: var(--color-text-faint);
	}
	.stats-bar-side-row {
		display: block;
		margin: 0 -0.25rem;
		padding: 0 0.25rem;
		border-radius: var(--radius-sm);
		transition: background-color var(--motion-fast) var(--ease);
	}
	.stats-bar-side-row:hover {
		background: var(--color-primary-tint-1);
	}
</style>
