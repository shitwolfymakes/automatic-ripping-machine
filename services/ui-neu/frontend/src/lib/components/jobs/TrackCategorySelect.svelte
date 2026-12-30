<script lang="ts">
	import { updateTrack } from '$lib/api/jobs';
	import { errorMessage } from '$lib/utils/errors';
	import { TRACK_ROLE_LABEL, categoryChoices, categoryEdit } from '$lib/jobs/track-roles';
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
	let autoLabel = $derived(track.category ? `Auto (${TRACK_ROLE_LABEL[track.category]})` : 'Auto');
	let error = $state<string | null>(null);

	async function pick(e: Event) {
		const select = e.currentTarget as HTMLSelectElement;
		error = null;
		try {
			await updateTrack(jobId, track.id, categoryEdit(select.value));
			onsaved?.();
		} catch (err) {
			error = errorMessage(err, 'Could not save the category');
			select.value = manual ?? 'auto';
		}
	}
</script>

<select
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
