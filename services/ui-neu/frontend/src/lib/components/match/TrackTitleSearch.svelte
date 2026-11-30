<script lang="ts">
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import SegmentedSwitch from '$lib/components/shared/SegmentedSwitch.svelte';
	import { errorMessage } from '$lib/utils/errors';
	import type { TrackView, MetadataCandidate, MediaType } from '$lib/types/api.gen';
	import { trackEpisodeBody, trackTitleBody } from '$lib/jobs/track-edit';
	import { clearTrackTitle, updateTrack } from '$lib/api/jobs';
	import { isAdmin } from '$lib/stores/auth';
	import { TitleEditDraft } from '$lib/stores/title-edit-draft.svelte';
	import type { TitleApplyValues } from '$lib/jobs/resolve';
	import TitleSearchPanel from './TitleSearchPanel.svelte';
	import EditBeforeUsing from './EditBeforeUsing.svelte';
	import TitleEditFields from './TitleEditFields.svelte';

	interface Props {
		jobId: string;
		track: TrackView;
		// The job's media type: the fallback for isSeries until a source or
		// the operator has set this title's role.
		mediaType?: MediaType | null;
		onapply?: () => void;
		onclear?: () => void;
		onclose?: () => void;
	}

	let { jobId, track, mediaType = null, onapply, onclear, onclose }: Props = $props();

	type Mode = 'match' | 'manual';
	const MODES: { value: Mode; label: string }[] = [
		{ value: 'match', label: 'Match' },
		{ value: 'manual', label: 'Manual' }
	];

	let mode = $state<Mode>('match');
	let applying = $state(false);
	let clearing = $state(false);
	let feedback = $state<{ type: 'success' | 'error'; message: string } | null>(null);

	let isSeries = $derived(track.role != null ? track.role === 'episode' : mediaType === 'tv');

	// "Edit before using" on a match, and the Manual fields: the same four
	// fields as the disc's, plus the track's edition.
	const draft = new TitleEditDraft();
	let editEdition = $state(track.edition ?? '');
	let editEpisodeNum = $state(track.episode_number != null ? String(track.episode_number) : '');
	let editEpisodeName = $state(track.episode_name ?? '');

	function openManual() {
		draft.title = track.title || (track.source_ref?.replace(/\.\w+$/, '') ?? '');
		draft.year = track.year != null ? String(track.year) : '';
		draft.type = isSeries ? 'series' : 'movie';
		draft.posterUrl = '';
		draft.posterEdited = false;
		mode = 'manual';
	}

	function chooseMode(next: Mode) {
		if (next === mode) return;
		if (next === 'manual') openManual();
		else mode = 'match';
		draft.close();
		feedback = null;
	}

	async function save(v: { title: string; year: string; isSeries: boolean; poster: string | null }) {
		applying = true;
		feedback = null;
		try {
			await updateTrack(jobId, track.id, {
				...trackTitleBody({
					title: v.title,
					year: v.year,
					type: v.isSeries ? 'series' : 'movie',
					posterUrl: v.poster ?? '',
					edition: editEdition
				}),
				...(isSeries && trackEpisodeBody({ episodeNumber: editEpisodeNum, episodeName: editEpisodeName }))
			});
			feedback = { type: 'success', message: 'Track title updated' };
			onapply?.();
		} catch (e) {
			feedback = { type: 'error', message: errorMessage(e, 'Update failed') };
		} finally {
			applying = false;
		}
	}

	function useMatch(c: MetadataCandidate) {
		const v: TitleApplyValues = draft.values(c);
		return save(v);
	}

	function applyManual() {
		return save({
			title: draft.title,
			year: draft.year,
			isSeries: draft.type === 'series',
			poster: draft.posterUrl
		});
	}

	async function handleClear() {
		clearing = true;
		feedback = null;
		try {
			await clearTrackTitle(jobId, track.id);
			feedback = { type: 'success', message: 'Reverted to job title' };
			onclear?.();
		} catch (e) {
			feedback = { type: 'error', message: errorMessage(e, 'Clear failed') };
		} finally {
			clearing = false;
		}
	}
</script>

<div class="stack-sm stack">
	<div class="flex items-center justify-between">
		<h5 class="eyebrow">
			Track {track.index} Title Override
		</h5>
		<div class="flex items-center gap-1.5">
			{#if track.title}
				<button
					type="button"
					onclick={handleClear}
					disabled={clearing}
					class="btn btn-warning track-title-search-action-btn"
				>
					{clearing ? 'Clearing...' : 'Clear Override'}
				</button>
			{/if}
			{#if onclose}
				<button type="button" onclick={onclose} title="Close" aria-label="Close" class="btn btn-icon">
					<Glyph name="x" class="h-4 w-4" />
				</button>
			{/if}
		</div>
	</div>

	<div>{@render modeSwitch()}</div>

	{#if mode === 'match'}
		<TitleSearchPanel
			searchType={isSeries ? 'tv' : 'movie'}
			initialQuery=""
			providerPlaceholder
			canUse={$isAdmin}
			useLabel="Use this match"
			{applying}
			onuse={useMatch}
			onreset={draft.close}
		>
			{#snippet detail(current)}
				<EditBeforeUsing {draft} candidate={current}>
					{#snippet extra()}
						{@render editionField()}
					{/snippet}
				</EditBeforeUsing>
			{/snippet}
		</TitleSearchPanel>
	{:else}
		<div class="stack-sm stack">
			<TitleEditFields {draft}>
				{#snippet extra()}
					{@render editionField()}
				{/snippet}
			</TitleEditFields>
			<div class="flex items-center gap-2">
				<button
					type="button"
					onclick={applyManual}
					disabled={applying || !draft.title.trim()}
					class="btn track-title-search-success-btn track-title-search-action-btn"
				>
					{applying ? 'Applying...' : 'Apply'}
				</button>
				{#if !draft.title.trim()}
					<span class="field-help">Add a title to apply.</span>
				{/if}
			</div>
		</div>
	{/if}

	{#if feedback}
		<p class="track-title-search-feedback" data-tone={feedback.type}>{feedback.message}</p>
	{/if}
</div>

{#snippet modeSwitch()}
	<SegmentedSwitch label="Title" name="Title source" options={MODES} value={mode} onchoose={chooseMode} />
{/snippet}

{#snippet episodeFields()}
	{#if isSeries}
		<label class="field">
			<span class="field-label">Episode</span>
			<input type="text" bind:value={editEpisodeNum} placeholder="Episode #" />
		</label>
		<label class="field">
			<span class="field-label">Episode name</span>
			<input type="text" bind:value={editEpisodeName} placeholder="Episode name" />
		</label>
	{/if}
{/snippet}

{#snippet editionField()}
	<div class="field sm:col-span-2">
		<label class="field">
			<span class="field-label">Edition</span>
			<input type="text" bind:value={editEdition} aria-describedby="edition-help-{track.id}" />
		</label>
		<span id="edition-help-{track.id}" class="field-help"
			>Names this version of the film in the rows and in output file names.</span
		>
	</div>
	{@render episodeFields()}
{/snippet}

<style>
	/* the buttons are 0.5rem/0.25rem padding with text-xs (12px/16px) -
	   .btn-sm's own padding (0.75rem/0.25rem) and line-height (inherited
	   1.25rem) both differ */
	.track-title-search-action-btn {
		min-height: auto;
		padding: 0.25rem 0.5rem;
		font-size: 0.75rem;
		line-height: 1rem;
		border: 0;
	}
	.btn-warning.track-title-search-action-btn {
		box-shadow: 0 0 0 1px color-mix(in srgb, var(--color-warning) 30%, transparent);
	}
	.track-title-search-success-btn {
		border: 0;
		background: var(--color-success);
		color: var(--color-on-primary);
	}
	.track-title-search-success-btn:hover {
		filter: brightness(0.9);
	}
	.track-title-search-feedback {
		font-size: 0.75rem;
		line-height: 1rem;
	}
	.track-title-search-feedback[data-tone='success'] {
		color: var(--color-success);
	}
	.track-title-search-feedback[data-tone='error'] {
		color: var(--color-danger);
	}
</style>
