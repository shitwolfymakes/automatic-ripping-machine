<script lang="ts">
	// Settings > Transcoding > Transcode concurrency: the global ceiling, how
	// the three lane limits add up against it, then one lane each for GPU
	// video (GpuLane, a limit per enabled card), CPU video and audio. The
	// config fields are the form's own rows (they save with its Save button),
	// each described by its backend help.
	import type { Snippet } from 'svelte';
	import type { ConfigFieldMeta, GpuView } from '$lib/types/api.gen';
	import { concurrencyLanes } from '$lib/settings/concurrency-lanes';
	import ConcurrencyLane from './ConcurrencyLane.svelte';
	import GpuLane from './GpuLane.svelte';
	import StackedBar from '$lib/components/shared/StackedBar.svelte';

	interface Props {
		/** The Transcoding group's fields; the section picks its three limits by key. */
		fields: ConfigFieldMeta[];
		/** The form's live values, so the totals follow unsaved edits. */
		values: Record<string, unknown>;
		/** The form's row for one field, given the id of the help that describes it. */
		fieldRow: Snippet<[ConfigFieldMeta, string | undefined]>;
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
</script>

<!-- A limit's row, then its backend help as the text that describes it. -->
{#snippet limit(f: ConfigFieldMeta)}
	{@render fieldRow(f, `concurrency-help-${f.key}`)}
	<p class="field-help" id="concurrency-help-{f.key}">{f.help}</p>
{/snippet}

<div class="stack stack-lg" data-testid="transcode-concurrency">
	{#if ceilingField}
		<div class="stack stack-sm">{@render limit(ceilingField)}</div>
	{/if}

	<div class="stack stack-sm">
		<div class="transcode-concurrency-total" data-testid="concurrency-total">
			<span>Lane limits against the ceiling</span>
			<strong class="transcode-concurrency-figure">{lanes.sum} of {lanes.ceiling}</strong>
		</div>
		<StackedBar segments={lanes.segments} label={lanes.barLabel} />
		{#if lanes.balance === 'over'}
			<p class="alert alert-warning">
				The lanes add up to more than the ceiling, so the ceiling decides: some lanes will sit below their own limit
				when everything is busy.
			</p>
		{:else if lanes.balance === 'under'}
			<p class="alert">
				The lanes add up to less than the ceiling, so the ceiling is never reached. Each lane is held by its own limit.
			</p>
		{/if}
	</div>

	<GpuLane bind:gpus {loaded} gpusHref="#transcoding/gpus" />

	<ConcurrencyLane lane="cpu" title="CPU video encodes">
		{#if cpuField}{@render limit(cpuField)}{/if}
	</ConcurrencyLane>

	<ConcurrencyLane lane="audio" title="Audio encodes">
		{#if audioField}{@render limit(audioField)}{/if}
	</ConcurrencyLane>
</div>

<style>
	.transcode-concurrency-total {
		display: flex;
		justify-content: space-between;
		gap: 0.75rem;
		font-size: 0.875rem;
		color: var(--color-text-secondary);
	}
	/* the total's own size (0.875rem), in the text colour */
	.transcode-concurrency-figure {
		font-variant-numeric: tabular-nums;
		color: var(--color-text);
	}
</style>
