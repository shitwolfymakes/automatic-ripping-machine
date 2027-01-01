<script lang="ts">
	import { episodeNumberError, parseEpisodeNumber } from '$lib/jobs/track-edit';

	interface Props {
		/** The title's episode number, or null for none yet. */
		number: number | null;
		/** The episode's name, shown beside a set number. */
		name: string | null;
		/** Names the input for its track. */
		label: string;
		disabled?: boolean;
		/** Called with the typed number, or null when cleared; a returned promise settles once the save has been read back. */
		onchange: (episode: number | null) => void | Promise<void>;
		/** Called on each keystroke, before the number is committed. */
		oninput?: () => void;
	}

	let { number, name, label, disabled = false, onchange, oninput }: Props = $props();

	// Text that is not a whole number ("3-4", "abc") stays in the field with this under it, unsaved.
	let invalid = $state<string | null>(null);

	// `value={number ?? ''}` writes the input only when the number changes, and a cleared field whose title
	// goes back to the same automatic number, or a save that failed, reads back the number it had. Once the
	// save settles the field shows the stored number again, unless the operator has typed something new.
	async function commit(input: HTMLInputElement) {
		const raw = input.value;
		invalid = episodeNumberError(raw);
		if (invalid) return;
		await onchange(parseEpisodeNumber(raw));
		if (input.value === raw) input.value = String(number ?? '');
	}
</script>

<!-- A title's episode number, typed in place, with the episode's name beside it. -->
<div class="review-tracks-table-episode">
	<input
		type="text"
		value={number ?? ''}
		onchange={(e) => commit(e.currentTarget)}
		oninput={() => {
			invalid = null;
			oninput?.();
		}}
		placeholder="--"
		aria-label={label}
		{disabled}
		class="field-control review-tracks-table-episode-input"
	/>
	{#if number != null && name}
		<span class="review-tracks-table-episode-name" data-testid="track-episode-name">{name}</span>
	{/if}
	{#if invalid}<span class="field-error" role="alert">{invalid}</span>{/if}
</div>

<style>
	.review-tracks-table-episode-input {
		width: 2.5rem;
		min-height: auto;
		padding: 0.125rem 0.25rem;
		text-align: center;
	}
	.review-tracks-table-episode {
		display: inline-flex;
		align-items: center;
		gap: 0.5rem;
		min-width: 0;
	}
	.review-tracks-table-episode-name {
		font-size: 0.875rem;
		color: var(--color-text-secondary);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
		max-width: 16rem;
	}
</style>
