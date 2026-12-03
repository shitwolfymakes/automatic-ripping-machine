<script lang="ts">
	// Settings > Transcoding > Transcode concurrency, a panel of its own under
	// the Transcode GPUs card. On top, side by side when there is room: the
	// global ceiling (the form's row: its label, a large limit; then its help)
	// and how the three lane limits add up against it. Under them, between rule lines, one lane
	// each for GPU video (GpuLane, a limit per enabled card), CPU video and
	// audio. The config fields are the form's own rows (they save with its
	// Save button), each named by its title and described by its backend help.
	import type { Snippet } from 'svelte';
	import type { ConfigFieldMeta, GpuView } from '$lib/types/api.gen';
	import { concurrencyLanes, type LANE_COLORS } from '$lib/settings/concurrency-lanes';
	import ConcurrencyLane, { laneTitleId } from './ConcurrencyLane.svelte';
	import GpuLane from './GpuLane.svelte';
	import StackedBar from '$lib/components/shared/StackedBar.svelte';

	interface Props {
		/** The Transcoding group's fields; the section picks its three limits by key. */
		fields: ConfigFieldMeta[];
		/** The form's live values, so the totals follow unsaved edits. */
		values: Record<string, unknown>;
		/** The form's row for one field, given the ids of the help that describes it and the title that names it. */
		fieldRow: Snippet<[ConfigFieldMeta, string | undefined, string?]>;
		/** The GPU list, shared with the Transcode GPUs card. */
		gpus: GpuView[];
		/** Whether that card has loaded the list yet. */
		loaded: boolean;
	}
	let { fields, values, fieldRow, gpus = $bindable(), loaded }: Props = $props();

	const field = (key: string) => fields.find((f) => f.key === key);
	const ceilingField = $derived(field('max_parallel_transcodes'));
	const cpuField = $derived(field('max_parallel_cpu_transcodes'));
	const audioField = $derived(field('max_parallel_audio_transcodes'));

	const lanes = $derived(
		concurrencyLanes(gpus, {
			ceiling: values.max_parallel_transcodes,
			cpu: values.max_parallel_cpu_transcodes,
			audio: values.max_parallel_audio_transcodes
		})
	);
	const helpId = (f: ConfigFieldMeta) => `concurrency-help-${f.key}`;
</script>

<!-- A config limit's lane: its backend help under the title, its row on the right. -->
{#snippet limitLane(lane: keyof typeof LANE_COLORS, title: string, f: ConfigFieldMeta)}
	<ConcurrencyLane {lane} {title}>
		{#snippet help()}
			<p class="field-help" id={helpId(f)}>{f.help}</p>
		{/snippet}
		{#snippet control()}
			{@render fieldRow(f, helpId(f), laneTitleId(lane))}
		{/snippet}
	</ConcurrencyLane>
{/snippet}

<section class="panel transcode-concurrency" data-testid="transcode-concurrency">
	<h3 class="panel-title">Transcode concurrency</h3>
	<div class="transcode-concurrency-top">
		{#if ceilingField}
			<div class="transcode-concurrency-ceiling" data-testid="concurrency-ceiling">
				{@render fieldRow(ceilingField, helpId(ceilingField))}
				<p class="field-help" id={helpId(ceilingField)}>{ceilingField.help}</p>
			</div>
		{/if}

		<div class="transcode-concurrency-lanes stack stack-sm">
			<div class="transcode-concurrency-total" data-testid="concurrency-total">
				<span>Lane limits against the ceiling</span>
				<strong class="transcode-concurrency-figure tabular">{lanes.sum} of {lanes.ceiling}</strong>
			</div>
			<StackedBar segments={lanes.segments} label={lanes.barLabel} />
			{#if lanes.balance === 'over'}
				<p class="alert alert-warning">
					The lanes add up to more than the ceiling, so the ceiling decides: some lanes will sit below their own limit
					when everything is busy.
				</p>
			{:else if lanes.balance === 'under'}
				<p class="field-help">
					The lanes add up to less than the ceiling, so the ceiling is never reached. Each lane is held by its own
					limit.
				</p>
			{/if}
		</div>
	</div>

	<div class="transcode-concurrency-list">
		<GpuLane bind:gpus {loaded} gpusHref="#transcoding/gpus" />
		{#if cpuField}{@render limitLane('cpu', 'CPU video encodes', cpuField)}{/if}
		{#if audioField}{@render limitLane('audio', 'Audio encodes', audioField)}{/if}
	</div>
</section>

<style>
	.transcode-concurrency {
		display: flex;
		flex-direction: column;
		gap: 1rem;
	}
	/* the heading's own margin is the stack gap here */
	.transcode-concurrency > .panel-title {
		margin-bottom: 0;
	}
	/* the ceiling (1 part, from 20rem) beside the lane bar (2 parts, from
	   30rem); stacked when the two don't fit side by side */
	.transcode-concurrency-top {
		display: flex;
		flex-wrap: wrap;
		align-items: flex-start;
		gap: 1.5rem;
	}
	.transcode-concurrency-ceiling {
		flex: 1 1 20rem;
		min-width: 0;
		display: flex;
		flex-direction: column;
		gap: 0.375rem;
	}
	/* the form row's own label (FieldLabel, with its docs link) reads as a */
	/* title here, like the lane titles */
	.transcode-concurrency-ceiling :global(.field-label) {
		font-weight: 600;
		color: var(--color-text);
	}
	/* the ceiling's limit is the section's headline figure: large and bold */
	.transcode-concurrency-ceiling :global(.field-control-number) {
		width: 7rem;
		min-height: 2.75rem;
		font-size: 1.25rem;
		font-weight: 700;
	}
	.transcode-concurrency-lanes {
		flex: 2 1 30rem;
		min-width: 0;
	}
	.transcode-concurrency-total {
		display: flex;
		justify-content: space-between;
		gap: 0.75rem;
		font-size: 0.75rem;
		color: var(--color-text-secondary);
	}
	.transcode-concurrency-figure {
		font-weight: 600;
		color: var(--color-text);
	}
	/* the lanes, under a rule line; each lane draws the line under it */
	.transcode-concurrency-list {
		border-top: 1px solid var(--color-border);
	}
</style>
