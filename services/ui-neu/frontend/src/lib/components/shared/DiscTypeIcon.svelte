<script lang="ts">
	import Glyph from './Glyph.svelte';
	import type { IconName } from '$lib/ui/icons/icon-names';

	interface Props {
		disctype: string | null | undefined;
		size?: string;
		/** The disc type's name is written beside the icon: the icon adds no name of its own. */
		decorative?: boolean;
	}

	let { disctype, size = 'h-6 w-6', decorative = false }: Props = $props();

	const DISC_ICON: Record<string, { name: IconName; label: string }> = {
		dvd: { name: 'disc-dvd', label: 'DVD' },
		bluray: { name: 'disc-bd', label: 'Blu-ray' },
		bluray4k: { name: 'disc-uhd', label: '4K UHD' },
		music: { name: 'disc-cd', label: 'CD' },
		data: { name: 'disc-data', label: 'Data' }
	};
	const UNKNOWN = { name: 'disc-unknown', label: 'Unknown' } as const;

	let entry = $derived(DISC_ICON[disctype ?? ''] ?? UNKNOWN);
	let classes = $derived(`${size} inline-block`);
</script>

{#if decorative}
	<Glyph name="disc" class={classes} />
{:else}
	<Glyph name={entry.name} class={classes} label={entry.label} />
{/if}
