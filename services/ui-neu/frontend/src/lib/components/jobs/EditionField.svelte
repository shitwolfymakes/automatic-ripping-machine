<script lang="ts">
	import { untrack } from 'svelte';
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import { updateTrack } from '$lib/api/jobs';
	import { errorMessage } from '$lib/utils/errors';
	import { editionClear, editionEdit } from '$lib/jobs/edition';
	import type { TrackEditRequest } from '$lib/types/api.gen';

	// The name of one version of the film, in a text box that is always shown; it becomes
	// {edition?} / {plex_edition?} in the output path. Enter or leaving the box saves; Escape puts back
	// the saved name. Revert (only after an operator edit) returns to the disc's name; Clear (only when
	// there is a name) leaves the version unnamed. An emptied box reverts an operator's name and clears
	// the disc's. Locked or without edit rights, the name is plain text.
	interface Props {
		jobId: string;
		trackId: string;
		edition: string | null | undefined;
		/** The operator set this name, so it can be reverted to the disc's. */
		edited?: boolean;
		canEdit: boolean;
		/** The transcode has started: the name shows as text. */
		locked?: boolean;
		onsaved?: () => void;
	}
	let { jobId, trackId, edition, edited = false, canEdit, locked = false, onsaved }: Props = $props();

	let saved = $derived(edition ?? '');
	let draft = $state('');
	// The saved name the box was last filled from.
	let filled = '';
	// The name last sent, so leaving the box after Enter does not send it twice.
	let sent = $state<string | null>(null);
	let busy = $state(false);
	let error = $state<string | null>(null);
	// Saves run one after another, so a Clear pressed while a typed name is saving lands last; the
	// buttons stay pressable during a save for that reason (a disabled button would drop a keyboard press).
	let queue: Promise<void> = Promise.resolve();

	$effect(() => {
		const name = saved;
		untrack(() => {
			// The box follows the saved name, unless the operator has typed on since the last save.
			if (draft.trim() === (sent ?? filled)) draft = name;
			filled = name;
			sent = null;
		});
	});

	function send(body: Omit<TrackEditRequest, 'track_id'>): Promise<void> {
		queue = queue.then(async () => {
			busy = true;
			error = null;
			try {
				await updateTrack(jobId, trackId, body);
				onsaved?.();
			} catch (e) {
				error = errorMessage(e, 'Save failed');
				// Nothing was saved: the same name can be sent again, and Escape goes back to the saved one.
				sent = null;
			} finally {
				busy = false;
			}
		});
		return queue;
	}

	function commit() {
		const name = draft.trim();
		if (name === (sent ?? saved)) return;
		// An emptied box reverts an operator's name; the disc's own name has nothing to revert to, so it is cleared.
		if (!name && edited) {
			revert();
			return;
		}
		sent = name;
		void send(name ? editionEdit(name) : editionClear());
	}

	function onkeydown(e: KeyboardEvent) {
		if (e.key === 'Enter') commit();
		else if (e.key === 'Escape') draft = sent ?? saved;
	}

	function press(body: Omit<TrackEditRequest, 'track_id'>, shown: string) {
		draft = shown;
		sent = shown;
		void send(body).then(() => {
			if (error) draft = saved;
		});
	}

	// The box shows the operator's name until the reload brings the disc's.
	function revert() {
		press(editionEdit(''), saved);
	}
</script>

{#if canEdit && !locked}
	<div class="edition-field" aria-busy={busy}>
		<input
			class="field-control"
			type="text"
			aria-label="Edition name"
			placeholder="No edition"
			bind:value={draft}
			onblur={commit}
			{onkeydown}
		/>
		{#if edited}
			<button
				type="button"
				class="btn btn-icon"
				aria-label="Revert to the disc's edition name"
				title="Revert to the disc's edition name"
				onmousedown={(e) => e.preventDefault()}
				onclick={revert}
			>
				<Glyph name="undo" class="h-4 w-4" />
			</button>
		{/if}
		{#if saved}
			<button
				type="button"
				class="btn btn-icon"
				aria-label="Clear edition name"
				title="Clear edition name"
				onmousedown={(e) => e.preventDefault()}
				onclick={() => press(editionClear(), '')}
			>
				<Glyph name="x" class="h-4 w-4" />
			</button>
		{/if}
	</div>
	{#if error}<span class="field-error" role="alert">{error}</span>{/if}
{:else if saved}
	<span>{saved}</span>
{/if}

<style>
	.edition-field {
		display: flex;
		align-items: center;
		gap: 0.25rem;
		min-width: 0;
	}
	.edition-field .field-control {
		min-width: 0;
		flex: 1 1 auto;
	}
</style>
