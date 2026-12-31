<script lang="ts">
	import { errorMessage } from '$lib/utils/errors';
	import type { JobView } from '$lib/types/api.gen';
	import { setJobMediaType } from '$lib/api/jobs';
	import ConfirmDialog from '$lib/components/shared/ConfirmDialog.svelte';
	import SegmentedSwitch from '$lib/components/shared/SegmentedSwitch.svelte';

	type MediaType = 'movie' | 'tv';

	interface Props {
		job: JobView;
		// Tracks whose episode number or role the user set by hand; switching to
		// Movie drops that work, so it asks first.
		handSetCount: number;
		onchanged: (type: MediaType) => void;
		/** The switch's size (SegmentedSwitch's). */
		size?: 'sm' | 'md';
	}
	let { job, handSetCount, onchanged, size = 'sm' }: Props = $props();

	const OPTIONS: { value: MediaType; text: string }[] = [
		{ value: 'movie', text: 'Movie' },
		{ value: 'tv', text: 'TV' }
	];

	let confirmOpen = $state(false);
	let saving = $state(false);
	let error = $state<string | null>(null);
	const current = $derived<MediaType>(job.media_type === 'tv' ? 'tv' : 'movie');
	const confirmMessage = $derived(
		`${handSetCount === 1 ? '1 track has' : `${handSetCount} tracks have`} episodes you set by hand. Switch to Movie anyway?`
	);

	async function apply(type: MediaType) {
		confirmOpen = false;
		saving = true;
		error = null;
		try {
			await setJobMediaType(job.id, type);
			onchanged(type);
		} catch (e) {
			error = errorMessage(e, 'Could not change the type');
		} finally {
			saving = false;
		}
	}

	// The switch reports only a change and is disabled while a save runs.
	function choose(type: MediaType) {
		if (type === 'movie' && handSetCount > 0) confirmOpen = true;
		else apply(type);
	}
</script>

<div class="media-type-switch">
	<SegmentedSwitch
		label="Media type"
		caption="Type"
		options={OPTIONS}
		value={current}
		disabled={saving}
		onchange={(v) => choose(v as MediaType)}
		{size}
	/>
	{#if error}
		<span class="media-type-switch-error" role="alert">{error}</span>
	{/if}
</div>
<ConfirmDialog
	open={confirmOpen}
	title="Switch to Movie?"
	message={confirmMessage}
	confirmLabel="Switch to Movie"
	variant="primary"
	onconfirm={() => apply('movie')}
	oncancel={() => (confirmOpen = false)}
/>

<style>
	.media-type-switch {
		display: inline-flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem;
	}
	.media-type-switch-error {
		font-size: 0.75rem;
		color: var(--color-danger-text);
	}
</style>
