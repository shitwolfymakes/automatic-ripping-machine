<script lang="ts">
	import { untrack } from 'svelte';
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import { errorMessage } from '$lib/utils/errors';
	import type { TrackView, ProviderRecordView, MediaType } from '$lib/types/api.gen';
	import { trackApplyBody } from '$lib/jobs/track-edit';
	import { EDITION_HELP } from '$lib/jobs/edition';
	import type { TitleApplyValues } from '$lib/jobs/resolve';
	import { clearTrackTitle, updateTrack } from '$lib/api/jobs';
	import { isAdmin } from '$lib/stores/auth';
	import { TitleEditDraft } from '$lib/stores/title-edit-draft.svelte';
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

	let applying = $state(false);
	let clearing = $state(false);
	let feedback = $state<{ type: 'success' | 'error'; message: string } | null>(null);

	let isSeries = $derived(track.role != null ? track.role === 'episode' : mediaType === 'tv');

	// Match searches a provider with the standard title search; Manual sets
	// the title by hand.
	type Mode = 'match' | 'manual';
	const MODES: { value: Mode; label: string }[] = [
		{ value: 'match', label: 'Match' },
		{ value: 'manual', label: 'Manual' }
	];
	let mode = $state<Mode>('match');

	// "Edit before using" on a match, and the Manual fields: the job title
	// search's four fields, plus the track's edition and, on a series track,
	// its episode. Those three follow the track until the operator types in
	// them, and a save sends only the ones the operator changed: a value set
	// elsewhere while this editor is open (an episode match landing, a cleared
	// edition) is not overwritten by a stale copy.
	const draft = new TitleEditDraft();
	let editEdition = $state('');
	let editEpisodeNum = $state('');
	let editEpisodeName = $state('');
	let seeded = $state.raw({ edition: '', num: '', name: '' });

	function fieldsOf(t: TrackView) {
		return {
			edition: t.edition ?? '',
			num: t.episode_number != null ? String(t.episode_number) : '',
			name: t.episode_name ?? ''
		};
	}
	const editionChanged = () => editEdition !== seeded.edition;
	const episodeChanged = () => editEpisodeNum !== seeded.num || editEpisodeName !== seeded.name;

	$effect(() => {
		const next = fieldsOf(track);
		untrack(() => {
			if (!editionChanged()) editEdition = next.edition;
			if (!episodeChanged()) {
				editEpisodeNum = next.num;
				editEpisodeName = next.name;
			}
			seeded = next;
		});
	});

	// The panel, so a Clear can close results that were for the cleared title.
	let panel = $state<TitleSearchPanel | null>(null);

	// The edition and episode typed in the edit fields go with the fields:
	// they were for the match or the mode just left, and a later save must
	// not send what is no longer on screen.
	function dropTyped() {
		editEdition = seeded.edition;
		editEpisodeNum = seeded.num;
		editEpisodeName = seeded.name;
	}

	function closeEdit() {
		draft.close();
		dropTyped();
	}

	function chooseMode(next: Mode) {
		if (next === mode) return;
		mode = next;
		closeEdit();
		feedback = null;
		if (next === 'manual') openByHand();
	}

	function openByHand() {
		// An untitled series track takes the show's title and year: its title
		// starts blank, and Apply then sends the episode alone. Any other
		// untitled track starts from its source's name.
		draft.title = track.title || (isSeries ? '' : (track.source_ref?.replace(/\.\w+$/, '') ?? ''));
		draft.year = track.year != null ? String(track.year) : '';
		draft.type = isSeries ? 'series' : 'movie';
		draft.posterUrl = '';
	}

	// What a save of these title values sends: the title edit, with the
	// edition and the episode only when the operator changed them. With a
	// blank title it is a changed episode alone; null when nothing is left.
	function editBody(v: TitleApplyValues) {
		return trackApplyBody(
			{
				title: v.title,
				year: v.year,
				type: v.isSeries ? 'series' : 'movie',
				posterUrl: v.poster ?? '',
				edition: editionChanged() ? editEdition : undefined
			},
			isSeries && episodeChanged() ? { episodeNumber: editEpisodeNum, episodeName: editEpisodeName } : null
		);
	}

	// What the Manual Apply sends; null while there is nothing to send.
	let manualBody = $derived(
		editBody({ title: draft.title, year: draft.year, isSeries: draft.type === 'series', poster: draft.posterUrl })
	);

	async function save(body: NonNullable<ReturnType<typeof editBody>>) {
		applying = true;
		feedback = null;
		// What is sent becomes the track's, so a second save sends only new
		// changes: read before the request, so text typed while it is on its
		// way stays a change. An edition typed beside a blank title is not
		// sent, and stays one too.
		const sent = {
			edition: 'edition' in body ? editEdition : seeded.edition,
			num: editEpisodeNum,
			name: editEpisodeName
		};
		try {
			await updateTrack(jobId, track.id, body);
			seeded = sent;
			feedback = { type: 'success', message: 'Track title updated' };
			onapply?.();
		} catch (e) {
			feedback = { type: 'error', message: errorMessage(e, 'Update failed') };
		} finally {
			applying = false;
		}
	}

	// A match is a title: a blanked one is refused, not saved as an episode edit.
	function useMatch(c: ProviderRecordView) {
		const values = draft.values(c);
		const body = values.title ? editBody(values) : null;
		if (!body) {
			feedback = { type: 'error', message: 'Title is required' };
			return;
		}
		return save(body);
	}

	function applyByHand() {
		/* v8 ignore next -- the Apply button is disabled while there is nothing to send */
		if (!manualBody) return;
		return save(manualBody);
	}

	async function handleClear() {
		clearing = true;
		feedback = null;
		try {
			await clearTrackTitle(jobId, track.id);
			feedback = { type: 'success', message: 'Reverted to job title' };
			panel?.closeResults();
			onclear?.();
		} catch (e) {
			feedback = { type: 'error', message: errorMessage(e, 'Clear failed') };
		} finally {
			clearing = false;
		}
	}
</script>

<div class="stack-sm stack panel-section">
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

	<!-- Match or Manual, on its own row -->
	<div class="tabs tabs-pills" role="radiogroup" aria-label="Title source">
		{#each MODES as option (option.value)}
			<button
				type="button"
				role="radio"
				class="tabs-tab"
				aria-checked={mode === option.value}
				data-selected={mode === option.value}
				onclick={() => chooseMode(option.value)}>{option.label}</button
			>
		{/each}
	</div>

	{#if mode === 'match'}
		<!-- The search box opens blank and nothing is searched until the operator asks.
		     The review table opens this editor for guests too, so Use is an admin's. -->
		<TitleSearchPanel
			bind:this={panel}
			searchType={isSeries ? 'tv' : 'movie'}
			initialQuery=""
			canUse={$isAdmin}
			useLabel="Use this match"
			{applying}
			onuse={useMatch}
			onreset={closeEdit}
		>
			{#snippet detail(current: ProviderRecordView)}
				<EditBeforeUsing {draft} candidate={current} extra={trackFields} onclose={dropTyped} />
			{/snippet}
		</TitleSearchPanel>
	{:else}
		<div class="stack-sm stack">
			<TitleEditFields {draft} extra={trackFields} />
			<div class="flex flex-wrap items-center gap-2">
				<button
					type="button"
					onclick={applyByHand}
					disabled={applying || !manualBody || !$isAdmin}
					class="btn track-title-search-success-btn track-title-search-action-btn"
				>
					{applying ? 'Applying...' : 'Apply'}
				</button>
				{#if !manualBody}
					<span class="field-help"
						>{isSeries ? 'Add a title or change the episode to apply.' : 'Add a title to apply.'}</span
					>
				{/if}
			</div>
		</div>
	{/if}

	{#if feedback}
		<p class="track-title-search-feedback" data-tone={feedback.type}>{feedback.message}</p>
	{/if}
</div>

<!-- The track's own fields beside the title fields: its edition and, on a series track, its episode. -->
{#snippet trackFields()}
	<div class="field sm:col-span-2">
		<label class="field">
			<span class="field-label">Edition</span>
			<input type="text" bind:value={editEdition} aria-describedby="edition-help-{track.id}" />
		</label>
		<span id="edition-help-{track.id}" class="field-help">{EDITION_HELP}</span>
	</div>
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
