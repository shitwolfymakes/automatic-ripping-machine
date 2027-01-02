<script lang="ts">
	import Alert from '$lib/components/shared/Alert.svelte';
	import { errorMessage } from '$lib/utils/errors';
	import { onMount, type Snippet } from 'svelte';
	import type { ConfigView, SettingsGroup } from '$lib/types/api.gen';
	import SchemaConfigForm from '$lib/components/settings/SchemaConfigForm.svelte';
	import { fetchSettings } from '$lib/api/settings';
	import { stepGroup } from '$lib/settings/sections';

	// The config fields a step owns, picked from CONFIG_FIELD_META by their
	// setup_step tag and rendered by the same SchemaConfigForm Settings uses
	// Steps wrap this and call save()/isSet() on Continue.
	let { step, children }: { step: string; children?: Snippet<[ConfigView]> } = $props();

	let group = $state<SettingsGroup | null>(null);
	let config = $state<ConfigView | null>(null);
	let loadError = $state<string | null>(null);
	let form: SchemaConfigForm | undefined = $state();

	onMount(async () => {
		try {
			const s = await fetchSettings();
			group = stepGroup(s.schema.groups, step);
			config = s.config;
		} catch (e) {
			loadError = errorMessage(e, 'Could not load settings');
		}
	});

	export async function save(): Promise<boolean> {
		return form ? form.save() : false;
	}
	export function isSet(key: string): boolean {
		return form ? form.isSet(key) : false;
	}
	export function current(): ConfigView | null {
		return config;
	}
	/** Re-read the config after a save: the MakeMKV key's verdict, for one, is
	 * written by a ripper after the form loaded. Keeps the last copy on failure. */
	export async function refresh(): Promise<ConfigView | null> {
		try {
			config = (await fetchSettings()).config;
		} catch {
			// The saved values stand; only the verdict may be stale.
		}
		return config;
	}
</script>

{#if loadError}
	<Alert tone="danger" role="alert">{loadError}</Alert>
{:else if group && config}
	<section class="panel config-fields-step">
		<SchemaConfigForm bind:this={form} {group} config={config as Record<string, unknown>} deferred bare />
	</section>
	{#if children}{@render children(config)}{/if}
{:else}
	<p class="config-fields-step-loading">Loading...</p>
{/if}

<style>
	.config-fields-step {
		padding: 1.25rem;
	}
	.config-fields-step-loading {
		color: var(--color-text-muted);
	}
</style>
