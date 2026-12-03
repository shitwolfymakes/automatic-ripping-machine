<script lang="ts">
	// A bar split into parts by value, with a legend under it. The track and
	// its sizing are the shared progress bar's (themes hook data-progress-track);
	// a part with no colour leaves the bare track showing (e.g. unused room).
	// A part worth 0 is left out of the bar, so it adds no gap, and stays in
	// the legend. To assistive tech the bar is one image named by `label`.
	interface Segment {
		key: string;
		label: string;
		value: number;
		/** CSS colour value, e.g. a var(--color-*) token; null leaves the track. */
		color: string | null;
	}
	let { segments, label }: { segments: Segment[]; label: string } = $props();
	const drawn = $derived(segments.filter((s) => s.value > 0));
</script>

<div class="stack stack-sm">
	<div class="progress">
		<div data-progress-track class="progress-track stacked-bar-track" role="img" aria-label={label}>
			{#each drawn as s (s.key)}
				<div
					class="stacked-bar-segment"
					data-segment={s.key}
					style:--segment-share={s.value}
					style:--segment-color={s.color ?? undefined}
				></div>
			{/each}
		</div>
	</div>
	<ul class="stacked-bar-legend">
		{#each segments as s (s.key)}
			<li class="stacked-bar-legend-item">
				<span
					class="stacked-bar-swatch"
					data-segment={s.key}
					style:--segment-color={s.color ?? undefined}
					aria-hidden="true"
				></span>
				{`${s.label} ${s.value}`}
			</li>
		{/each}
	</ul>
</div>

<style>
	/* the shared track, laid out as a row of parts with a hairline between
	   them; taller than a progress meter, at a control's corner radius, so
	   the parts read as blocks */
	.stacked-bar-track {
		display: flex;
		gap: 2px;
		height: 1rem;
		border-radius: var(--radius-md);
	}
	.stacked-bar-segment {
		flex: var(--segment-share) 1 0;
		background: var(--segment-color, transparent);
	}
	.stacked-bar-legend {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem 1rem;
		font-size: 0.75rem;
		color: var(--color-text-secondary);
	}
	.stacked-bar-legend-item {
		display: inline-flex;
		align-items: center;
		gap: 0.375rem;
	}
	/* a colourless part's swatch is the bare track, outlined so it reads */
	.stacked-bar-swatch {
		width: 0.5rem;
		height: 0.5rem;
		border-radius: 2px;
		border: 1px solid var(--segment-color, var(--color-border-strong));
		background: var(--segment-color, var(--color-primary-tint-2));
	}
</style>
