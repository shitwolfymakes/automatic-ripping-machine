<script lang="ts">
	import { onMount } from 'svelte';
	import type { GpuView, SetupView } from '$lib/types/api.gen';
	import GpusCard from '$lib/components/shared/GpusCard.svelte';
	import GpuLane from '$lib/components/settings/GpuLane.svelte';
	import { fetchSystemDiagnostics } from '$lib/api/system';
	import { transcoderEnabled } from '$lib/stores/config';
	import { serviceHost } from '$lib/dashboard/system-health';
	import SetupConfigFields from '../SetupConfigFields.svelte';
	import type { StepCommitResult } from '../../../setup/steps';

	// Step 7 (optional): graphics devices with a live encoder test, each
	// enabled card's limit (the GPU lane, sharing the card's list), and the
	// encode switches. A ripper-only install has nothing to set.
	let { view }: { view: SetupView; setBlocked?: (reason: string | null) => void } = $props();
	void view;
	let fields: SetupConfigFields | undefined = $state();
	let location = $state<{ label: string } | null>(null);
	let gpus = $state<GpuView[]>([]);
	let gpusLoaded = $state(false);

	onMount(async () => {
		if (!$transcoderEnabled) return;
		try {
			const tc = (await fetchSystemDiagnostics()).checks.find((c) => c.name === 'transcoder');
			const host = tc ? serviceHost(tc) : null;
			if (host) location = { label: host };
		} catch {
			location = null;
		}
	});

	export async function commit(): Promise<StepCommitResult> {
		if (!$transcoderEnabled) return 'done';
		if (!fields || !(await fields.save())) return false;
		return 'done';
	}
</script>

{#if !$transcoderEnabled}
	<section class="panel" data-testid="transcoding-ripper-only">
		<p>This install only rips; encoding happens elsewhere or not at all.</p>
	</section>
{:else}
	<div class="stack stack-lg">
		<GpusCard {location} bind:gpus bind:loaded={gpusLoaded} />
		<section class="panel"><GpuLane bind:gpus loaded={gpusLoaded} /></section>
		<SetupConfigFields bind:this={fields} step="transcoding" />
	</div>
{/if}
