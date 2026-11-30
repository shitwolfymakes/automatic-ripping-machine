<script lang="ts">
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import { updateTrack } from '$lib/api/jobs';
	import { trackFilenameBody } from '$lib/jobs/track-edit';
	import { errorMessage } from '$lib/utils/errors';

	// A track's output name in the Filename cell. An admin clicks it to open the custom-filename editor in
	// the cell: the input starts from the generated name; saving a different name marks the file custom,
	// and "Use generated name" (offered while a custom name is saved) clears it again.
	interface Props {
		jobId: string;
		trackId: string;
		trackIndex: number;
		/** The name the output gets now: the generated one, or the saved custom one. */
		name: string;
		/** A custom filename is saved on the track. */
		custom: boolean;
		canEdit: boolean;
		onsaved?: () => void;
	}
	let { jobId, trackId, trackIndex, name, custom, canEdit, onsaved }: Props = $props();

	let editing = $state(false);
	let draft = $state('');
	let busy = $state(false);
	let error = $state<string | null>(null);
	let input = $state<HTMLInputElement | undefined>(undefined);

	function open() {
		draft = name;
		error = null;
		editing = true;
	}
	$effect(() => {
		if (editing) input?.focus();
	});

	function cancel() {
		editing = false;
		error = null;
	}

	async function send(raw: string) {
		busy = true;
		error = null;
		try {
			await updateTrack(jobId, trackId, trackFilenameBody(raw));
			editing = false;
			onsaved?.();
		} catch (e) {
			error = errorMessage(e, 'Save failed');
		} finally {
			busy = false;
		}
	}

	function save() {
		// The name as it already is is no change: leave the generated name alone.
		if (draft.trim() === name) cancel();
		else send(draft);
	}

	function onkeydown(e: KeyboardEvent) {
		if (e.key === 'Enter') {
			e.preventDefault();
			save();
		} else if (e.key === 'Escape') {
			e.preventDefault();
			cancel();
		}
	}
</script>

{#if editing}
	<div class="filename-editor stack-sm stack">
		<label class="field">
			<span class="field-label">Custom filename</span>
			<input bind:this={input} bind:value={draft} type="text" class="mono" disabled={busy} {onkeydown} />
		</label>
		<span class="field-help"
			>Starts from the generated name. Once changed, the file is marked custom and stops following the session output
			path.</span
		>
		<div class="flex flex-wrap items-center gap-1.5">
			<button type="button" class="btn btn-primary btn-sm" disabled={busy} onclick={save}>Save</button>
			<button type="button" class="btn btn-ghost btn-sm" disabled={busy} onclick={cancel}>Cancel</button>
			{#if custom}
				<button type="button" class="btn btn-ghost btn-sm" disabled={busy} onclick={() => send('')}>
					<Glyph name="undo" class="h-3.5 w-3.5" />
					Use generated name
				</button>
			{/if}
		</div>
		{#if error}<span class="field-error" role="alert">{error}</span>{/if}
	</div>
{:else if canEdit}
	<button
		type="button"
		class="filename-editor-value"
		aria-label="Edit filename for track {trackIndex}"
		title="Edit"
		onclick={open}>{name}</button
	>
{:else}
	<span>{name}</span>
{/if}

<style>
	.filename-editor {
		min-width: 18rem;
		white-space: normal;
	}
	.filename-editor-value {
		display: block;
		max-width: 100%;
		overflow: hidden;
		text-overflow: ellipsis;
		padding: 0 0.25rem 1px;
		border: 1px dashed var(--color-border);
		border-radius: var(--radius-sm);
		background: none;
		font: inherit;
		color: inherit;
		text-align: left;
		cursor: text;
	}
	.filename-editor-value:hover,
	.filename-editor-value:focus-visible {
		border-color: var(--color-primary);
		background: var(--color-primary-tint-2);
		outline: none;
	}
</style>
