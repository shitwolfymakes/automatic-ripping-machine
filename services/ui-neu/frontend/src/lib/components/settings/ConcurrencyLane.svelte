<script lang="ts" module>
	/** Id of a lane's title, for the control it names. */
	export const laneTitleId = (lane: string) => `concurrency-lane-title-${lane}`;
</script>

<script lang="ts">
	// One lane of the transcode concurrency layout, between rule lines. A row:
	// the lane's colour as an accent bar, the title and help beside it, and the
	// lane's limit right-aligned on the right; the limit wraps under the help,
	// still on the right, when narrow. `children` runs under that row at the
	// lane's full width (the GPU lane's cards). The title's id names the limit
	// (`laneTitleId`). Lane limits share one width, `--lane-limit-width`.
	// `limitLabel` is a caption beside the limit ("Encodes at once"), the
	// same caption the GPU lane puts beside each card's limit.
	import type { Snippet } from 'svelte';
	import { LANE_COLORS } from '$lib/settings/concurrency-lanes';

	interface Props {
		lane: keyof typeof LANE_COLORS;
		title: string;
		help?: Snippet;
		control?: Snippet;
		limitLabel?: string;
		children?: Snippet;
	}
	let { lane, title, help, control, limitLabel, children }: Props = $props();
</script>

<div class="concurrency-lane" style:--lane-color={LANE_COLORS[lane]} data-testid="concurrency-lane-{lane}">
	<div class="concurrency-lane-row">
		<div class="concurrency-lane-head">
			<span class="concurrency-lane-accent" aria-hidden="true"></span>
			<div class="concurrency-lane-text">
				<h4 class="concurrency-lane-title" id={laneTitleId(lane)}>{title}</h4>
				{@render help?.()}
			</div>
		</div>
		{#if control}
			<div class="concurrency-lane-control">
				{#if limitLabel}<span class="concurrency-lane-limit-label">{limitLabel}</span>{/if}
				{@render control()}
			</div>
		{/if}
	</div>
	{#if children}
		<div class="concurrency-lane-body stack stack-sm">{@render children()}</div>
	{/if}
</div>

<style>
	/* a lane between rule lines (the list draws the top one); the last lane
	   sits on the panel's own padding */
	.concurrency-lane {
		--lane-limit-width: 4.5rem;
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
		padding: 1rem 0;
		border-bottom: 1px solid var(--color-border);
	}
	.concurrency-lane:last-child {
		padding-bottom: 0;
		border-bottom: 0;
	}
	/* the title side (1 part, from 15rem) beside the limit (3 parts, from
	   35rem): the help wraps narrow, and the limit wraps under it when the
	   two don't fit */
	.concurrency-lane-row {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 1rem;
	}
	.concurrency-lane-head {
		flex: 1 1 15rem;
		min-width: 0;
		display: flex;
		gap: 0.75rem;
	}
	.concurrency-lane-accent {
		flex: none;
		width: 4px;
		border-radius: 2px;
		background: var(--lane-color);
	}
	.concurrency-lane-text {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
		min-width: 0;
	}
	/* inset by a card box's padding and border, so the limit sits level with
	   the card limits in the GPU lane */
	.concurrency-lane-control {
		flex: 3 1 35rem;
		min-width: 0;
		display: flex;
		align-items: center;
		justify-content: flex-end;
		gap: 0.75rem;
		padding-right: calc(0.75rem + 1px);
	}
	/* the limit's caption, as the GPU lane's card caption */
	.concurrency-lane-limit-label {
		white-space: nowrap;
		font-size: 0.75rem;
		color: var(--color-text-secondary);
	}
	/* the form's number input (drawn by the caller's row) at the lane limit width */
	.concurrency-lane-control :global(.field-control-number) {
		width: var(--lane-limit-width);
	}
	.concurrency-lane-title {
		font-size: 0.875rem;
		font-weight: 600;
		color: var(--color-text);
	}
</style>
