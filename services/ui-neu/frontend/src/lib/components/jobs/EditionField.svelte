<script lang="ts">
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import InlineField from '$lib/components/shared/InlineField.svelte';
	import { updateTrack } from '$lib/api/jobs';
	import { errorMessage } from '$lib/utils/errors';
	import { editionClear, editionEdit } from '$lib/jobs/edition';

	// The name of one version of the film, edited in place; it becomes {edition?} / {plex_edition?} in the
	// output path, with one version kept or several. Revert returns to the disc's name, clear leaves the version unnamed.
	interface Props {
		jobId: string;
		trackId: string;
		edition: string | null | undefined;
		/** The operator set this name, so it can be reverted to the disc's. */
		edited?: boolean;
		canEdit: boolean;
		onsaved?: () => void;
	}
	let { jobId, trackId, edition, edited = false, canEdit, onsaved }: Props = $props();

	let busy = $state(false);
	let error = $state<string | null>(null);

	async function save(raw: string) {
		await updateTrack(jobId, trackId, editionEdit(raw));
		onsaved?.();
	}

	async function run(body: ReturnType<typeof editionEdit>) {
		busy = true;
		error = null;
		try {
			await updateTrack(jobId, trackId, body);
			onsaved?.();
		} catch (e) {
			error = errorMessage(e, 'Save failed');
		} finally {
			busy = false;
		}
	}
</script>

<div class="edition-field">
	<span class="edition-field-label">Edition</span>
	<div class="edition-field-value">
		<InlineField label="edition name" value={edition} {canEdit} onsave={save} />
	</div>
	{#if edited}
		<span class="badge badge-sm badge-info">Edited</span>
	{/if}
	{#if canEdit}
		{#if edited}
			<button
				type="button"
				class="btn btn-icon"
				aria-label="Revert to the disc's edition name"
				title="Revert to the disc's edition name"
				disabled={busy}
				onclick={() => run(editionEdit(''))}
			>
				<Glyph name="undo" />
			</button>
		{/if}
		{#if edition}
			<button
				type="button"
				class="btn btn-icon"
				aria-label="Clear edition name"
				title="Clear edition name"
				disabled={busy}
				onclick={() => run(editionClear())}
			>
				<Glyph name="x" />
			</button>
		{/if}
	{/if}
</div>
{#if error}<span class="field-error">{error}</span>{/if}

<style>
	.edition-field {
		display: flex;
		align-items: center;
		gap: 0.375rem;
	}
	.edition-field-label {
		color: var(--color-text-muted);
	}
	.edition-field-value {
		min-width: 0;
		flex: 0 1 auto;
	}
</style>
