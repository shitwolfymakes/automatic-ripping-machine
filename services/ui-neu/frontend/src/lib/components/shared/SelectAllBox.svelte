<script lang="ts">
	// A table header's box that ticks or unticks every title in `tracks`: mixed while only some are
	// ticked. The caller saves the edits and answers whether they were saved.
	import type { TickEdit } from '$lib/jobs/rip-plan';

	interface Props {
		/** The titles whose tick can change; with none, no box. */
		tracks: { id: string; excluded?: boolean | null }[];
		label: string;
		disabled?: boolean;
		onset: (edits: TickEdit[]) => Promise<boolean>;
	}
	let { tracks, label, disabled = false, onset }: Props = $props();

	let busy = $state(false);
	const ticked = $derived(tracks.filter((t) => !t.excluded).length);
	const all = $derived(ticked === tracks.length);
	const some = $derived(ticked > 0 && !all);

	async function toggle(input: HTMLInputElement) {
		const excluded = all;
		const edits = tracks.filter((t) => !!t.excluded !== excluded).map((t) => ({ track_id: t.id, excluded }));
		busy = true;
		const saved = await onset(edits);
		busy = false;
		if (saved) return;
		input.checked = all;
		input.indeterminate = some;
	}
</script>

{#if tracks.length > 0}
	<input
		type="checkbox"
		aria-label={label}
		checked={all}
		indeterminate={some}
		disabled={disabled || busy}
		onchange={(e) => toggle(e.currentTarget)}
	/>
{/if}
