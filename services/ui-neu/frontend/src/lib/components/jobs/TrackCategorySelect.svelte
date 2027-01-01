<script lang="ts">
	import { untrack } from 'svelte';
	import { updateTrack } from '$lib/api/jobs';
	import { errorMessage } from '$lib/utils/errors';
	import { TRACK_ROLE_LABEL, autoChoiceLabel, categoryChoices, categoryEdit } from '$lib/jobs/track-roles';
	import { isManual } from '$lib/jobs/provenance';
	import type { TrackView } from '$lib/types/api.gen';

	// The category a title's output goes under: Auto leaves it to TheDiscDB and the title's length, a pick pins it.
	interface Props {
		jobId: string;
		track: TrackView;
		isTv: boolean;
		/** The category was saved. */
		onsaved?: () => void;
	}
	let { jobId, track, isTv, onsaved }: Props = $props();

	let manual = $derived(isManual(track.identity_provenance, 'role') && track.role ? track.role : null);
	let choices = $derived.by(() => {
		const all = categoryChoices(isTv);
		return manual && !all.includes(manual) ? [manual, ...all] : all;
	});
	let autoLabel = $derived(autoChoiceLabel(track.category, manual !== null));
	let error = $state<string | null>(null);
	let select = $state<HTMLSelectElement>();
	let saving = $state(false);

	// `value={manual ?? 'auto'}` writes the select only when that value changes. A pick the backend does not keep
	// (it restates the role an automatic source already set) changes nothing, so the pick would stay on screen.
	// Each reload of the track puts the stored choice back, except while a save is on its way.
	$effect(() => {
		const stored = manual ?? 'auto';
		if (track && select && !untrack(() => saving)) select.value = stored;
	});

	async function pick(e: Event) {
		const picked = e.currentTarget as HTMLSelectElement;
		error = null;
		saving = true;
		try {
			await updateTrack(jobId, track.id, categoryEdit(picked.value));
			onsaved?.();
		} catch (err) {
			error = errorMessage(err, 'Could not save the category');
			picked.value = manual ?? 'auto';
		} finally {
			saving = false;
		}
	}
</script>

<select
	bind:this={select}
	class="field-control"
	aria-label="Category for track {track.index}"
	value={manual ?? 'auto'}
	onchange={pick}
	onclick={(e) => e.stopPropagation()}
>
	<option value="auto">{autoLabel}</option>
	{#each choices as role (role)}
		<option value={role}>{TRACK_ROLE_LABEL[role]}</option>
	{/each}
</select>
{#if error}<span class="field-error" role="alert">{error}</span>{/if}
