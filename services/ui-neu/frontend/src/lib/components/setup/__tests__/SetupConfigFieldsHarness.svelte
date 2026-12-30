<script lang="ts">
	// Renders SetupConfigFields with a children snippet, which reads the loaded config.
	import SetupConfigFields from '../SetupConfigFields.svelte';

	let fields: SetupConfigFields | undefined = $state();
	export const api = () => fields;
</script>

<SetupConfigFields bind:this={fields} step="makemkv">
	{#snippet children(config)}
		<p data-testid="child">{String((config as Record<string, unknown>).makemkv_key)}</p>
	{/snippet}
</SetupConfigFields>
