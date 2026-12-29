<script lang="ts">
	import type { SetupView } from '$lib/types/api.gen';
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import SetupConfigFields from '../SetupConfigFields.svelte';
	import type { StepCommitResult } from '../../../setup/steps';
	import { metadataProviders } from '$lib/stores/metadata-providers.svelte';
	import { keylessLookups, keylessServices, movieLookupKeys } from '$lib/setup/metadata-services';

	// Step 5 (optional): identification keys, tested in place.
	let { view }: { view: SetupView; setBlocked?: (reason: string | null) => void } = $props();
	void view;
	let fields: SetupConfigFields | undefined = $state();

	// The services that need nothing from the operator, from the provider list.
	const keyless = $derived(keylessServices(metadataProviders.list));
	const lookups = $derived(
		new Intl.ListFormat('en', { type: 'conjunction' }).format(keylessLookups(metadataProviders.list))
	);

	// Done once a key that lets ARM look movies up is set.
	export async function commit(): Promise<StepCommitResult> {
		const form = fields;
		if (!form || !(await form.save())) return false;
		return movieLookupKeys(metadataProviders.list).some((key) => form.isSet(key)) ? 'done' : 'attention';
	}
</script>

<div class="stack stack-lg">
	<SetupConfigFields bind:this={fields} step="metadata" />

	<section class="panel stack">
		<h2 class="metadata-step-title">Already working</h2>
		<p class="metadata-step-help">Disc databases, TV episode lookup and music CDs work without any key.</p>
		<ul class="metadata-step-keyless">
			{#each keyless as k (k.name)}
				<li class="list-row list-row-compact metadata-step-row">
					<span class="metadata-step-name">{k.name}</span>
					<span class="metadata-step-what">{k.what}</span>
					<span class="chip chip-sm chip-success"><Glyph name="check" class="h-3 w-3" />No key needed</span>
				</li>
			{/each}
		</ul>
	</section>

	<p class="metadata-step-help">
		<Glyph name="info" class="inline h-4 w-4" /> If you skip this step, ARM still identifies discs with {lookups}, which
		need no key, and you confirm the rest by hand.
	</p>
</div>

<style>
	.metadata-step-title {
		font-size: 1.0625rem;
		font-weight: 600;
	}
	.metadata-step-help {
		font-size: 0.875rem;
		color: var(--color-text-muted);
	}
	.metadata-step-keyless {
		margin: 0;
		padding: 0;
		list-style: none;
	}
	.metadata-step-row {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.25rem 1rem;
		cursor: default;
	}
	.metadata-step-name {
		min-width: 9rem;
		font-weight: 600;
	}
	.metadata-step-what {
		flex: 1 1 10rem;
		font-size: 0.875rem;
		color: var(--color-text-muted);
	}
</style>
