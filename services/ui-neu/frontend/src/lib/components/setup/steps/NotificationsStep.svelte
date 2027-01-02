<script lang="ts">
	import Alert from '$lib/components/shared/Alert.svelte';
	import { errorMessage } from '$lib/utils/errors';
	import type { SetupView } from '$lib/types/api.gen';
	import ChannelQuickAdd from '$lib/components/notifications/ChannelQuickAdd.svelte';
	import type { StepCommitResult } from '../../../setup/steps';

	// Step 8 (optional): one phone or chat channel. Continue
	// with nothing picked is the same as Skip.
	let { view }: { view: SetupView; setBlocked?: (reason: string | null) => void } = $props();
	void view;
	let quick: ChannelQuickAdd | undefined = $state();
	let error = $state<string | null>(null);

	export async function commit(): Promise<StepCommitResult> {
		if (!quick) return 'skip';
		error = null;
		try {
			return (await quick.save()) === 'created' ? 'done' : 'skip';
		} catch (e) {
			error = errorMessage(e, 'Adding the channel failed');
			return false;
		}
	}
</script>

<section class="panel">
	<ChannelQuickAdd bind:this={quick} />
	{#if error}<Alert tone="danger" class="mt-3" role="alert">{error}</Alert>{/if}
</section>
