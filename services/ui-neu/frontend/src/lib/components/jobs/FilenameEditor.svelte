<script lang="ts">
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import InlineField from '$lib/components/shared/InlineField.svelte';
	import { updateTrack } from '$lib/api/jobs';
	import { trackFilenameBody } from '$lib/jobs/track-edit';

	// A track's output name in the Filename cell, edited in place. The input starts from the generated
	// name; saving a different name marks the file custom, and "Use generated name" (offered while a
	// custom name is saved) hands the name back to the automatic sources.
	interface Props {
		jobId: string;
		trackId: string;
		trackIndex: number;
		/** The name the output gets now: the generated one, or the saved custom one. */
		name: string;
		/** The operator saved a custom filename on the track: the one "Use generated name" takes back. */
		custom: boolean;
		canEdit: boolean;
		onsaved?: () => void;
	}
	let { jobId, trackId, trackIndex, name, custom, canEdit, onsaved }: Props = $props();

	async function save(raw: string) {
		await updateTrack(jobId, trackId, trackFilenameBody(raw));
		onsaved?.();
	}
</script>

<InlineField label="filename for track {trackIndex}" value={name} {canEdit} class="mono" onsave={save}>
	{#snippet footer({ busy, save: commit, cancel, submit })}
		<span class="field-help"
			>Starts from the generated name. Once changed, the file is marked custom and stops following the session output
			path.</span
		>
		<div class="flex flex-wrap items-center gap-1.5">
			<button type="button" class="btn btn-primary btn-sm" disabled={busy} onclick={commit}>Save</button>
			<button type="button" class="btn btn-ghost btn-sm" disabled={busy} onclick={cancel}>Cancel</button>
			{#if custom}
				<button type="button" class="btn btn-ghost btn-sm" disabled={busy} onclick={() => submit('')}>
					<Glyph name="undo" class="h-3.5 w-3.5" />
					Use generated name
				</button>
			{/if}
		</div>
	{/snippet}
</InlineField>
