<script lang="ts">
	// Settings > Transcoding > Transcode concurrency: the global ceiling, how
	// the three lane limits add up against it, then one lane each for GPU
	// video (a limit per enabled card), CPU video and audio. The config fields
	// are the form's own rows (they save with its Save button); a card's limit
	// saves through the GPU API as soon as it is entered, into the GPU list
	// this section shares with the Transcode GPUs card above it.
	import type { Snippet } from 'svelte';
	import type { ConfigFieldMeta, GpuView } from '$lib/types/api.gen';
	import { updateGpu } from '$lib/api/gpus';
	import { isAdmin } from '$lib/stores/auth';
	import { cardLimit, concurrencyLanes, LANE_COLORS } from '$lib/settings/concurrency-lanes';
	import { gpuVendorLabel } from '$lib/gpus/gpu-row-state';
	import GpuInventoryRow from '$lib/components/shared/GpuInventoryRow.svelte';
	import InlineField from '$lib/components/shared/InlineField.svelte';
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

	async function setLimit(g: GpuView, raw: string) {
		const updated = await updateGpu(g.id, { max_concurrent_tasks: cardLimit(raw) });
		gpus = gpus.map((x) => (x.id === g.id ? updated : x));
	}
</script>

<div class="stack stack-lg" data-testid="transcode-concurrency">
	{#if ceilingField}
		<div class="stack stack-sm">
			{@render fieldRow(ceilingField, 'concurrency-ceiling-help')}
			<p class="field-help" id="concurrency-ceiling-help">
				The global ceiling. Every transcode container counts against it, whichever lane below it runs in. Applies from
				the next dispatcher tick.
			</p>
		</div>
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

	<div
		class="transcode-concurrency-lane stack stack-sm"
		style:--lane-color={LANE_COLORS.gpu}
		data-testid="concurrency-lane-gpu"
	>
		<h4 class="transcode-concurrency-lane-title">GPU video encodes</h4>
		<p class="field-help">
			One limit per card. An integrated GPU shares the processor's power and memory, so a second encode there also slows
			the CPU. Cards are added, probed and removed under <a href="#transcoding/gpus">Transcode GPUs</a>.
		</p>
		{#if !loaded}
			<p class="field-help">Loading cards...</p>
		{:else}
			<p class="transcode-concurrency-figure">{lanes.gpuSummary}</p>
			{#each lanes.cards as g (g.id)}
				<div data-testid="concurrency-card-{g.id}">
					<GpuInventoryRow gpu={g}>
						{#snippet controls()}
							<span class="field-help">Encodes at once</span>
							<InlineField
								label="Encodes at once for {gpuVendorLabel(g.vendor)} {g.device_path}"
								value={String(g.max_concurrent_tasks)}
								type="number"
								min={1}
								canEdit={$isAdmin}
								onsave={(raw) => setLimit(g, raw)}
							/>
						{/snippet}
					</GpuInventoryRow>
				</div>
			{/each}
		{/if}
	</div>

	<div
		class="transcode-concurrency-lane stack stack-sm"
		style:--lane-color={LANE_COLORS.cpu}
		data-testid="concurrency-lane-cpu"
	>
		<h4 class="transcode-concurrency-lane-title">CPU video encodes</h4>
		{#if cpuField}{@render fieldRow(cpuField, 'concurrency-cpu-help')}{/if}
		<p class="field-help" id="concurrency-cpu-help">
			One limit for the whole host. Software x264 and x265 encodes, including a GPU-capable task that fell back to the
			CPU.
		</p>
	</div>

	<div
		class="transcode-concurrency-lane stack stack-sm"
		style:--lane-color={LANE_COLORS.audio}
		data-testid="concurrency-lane-audio"
	>
		<h4 class="transcode-concurrency-lane-title">Audio encodes</h4>
		{#if audioField}{@render fieldRow(audioField, 'concurrency-audio-help')}{/if}
		<p class="field-help" id="concurrency-audio-help">One limit. CD tracks encoded at once, one task per track.</p>
	</div>
</div>

<style>
	.transcode-concurrency-total {
		display: flex;
		justify-content: space-between;
		gap: 0.75rem;
		font-size: 0.875rem;
		color: var(--color-text-secondary);
	}
	.transcode-concurrency-figure {
		font-size: 0.875rem;
		font-variant-numeric: tabular-nums;
		color: var(--color-text);
	}
	/* each lane carries its colour from the bar as a left accent */
	.transcode-concurrency-lane {
		border-left: 3px solid var(--lane-color);
		padding-left: 0.75rem;
	}
	.transcode-concurrency-lane-title {
		font-size: 0.875rem;
		font-weight: 600;
		color: var(--color-text);
	}
</style>
