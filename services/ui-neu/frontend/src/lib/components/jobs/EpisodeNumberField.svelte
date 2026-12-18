<script lang="ts">
	import { parseEpisodeNumber } from '$lib/jobs/track-edit';

	interface Props {
		/** The title's episode number, or null for none yet. */
		number: number | null;
		/** The episode's name, shown beside a set number. */
		name: string | null;
		/** Names the input for its track. */
		label: string;
		disabled?: boolean;
		/** Called with the typed number, or null when cleared. */
		onchange: (episode: number | null) => void;
		/** Called on each keystroke, before the number is committed. */
		oninput?: () => void;
	}

	let { number, name, label, disabled = false, onchange, oninput }: Props = $props();
</script>

<!-- A title's episode number, typed in place, with the episode's name beside it. -->
<div class="review-tracks-table-episode">
	<input
		type="text"
		value={number ?? ''}
		onchange={(e) => onchange(parseEpisodeNumber(e.currentTarget.value))}
		{oninput}
		placeholder="--"
		aria-label={label}
		{disabled}
		class="field-control review-tracks-table-episode-input"
	/>
	{#if number != null && name}
		<span class="review-tracks-table-episode-name" data-testid="track-episode-name">{name}</span>
	{/if}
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
