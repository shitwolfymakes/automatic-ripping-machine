<script lang="ts">
	import { idLabel, idLink } from '$lib/settings/provider-labels';
	import { CROSS_REFERENCE_ID } from '$lib/jobs/metadata';
	import PosterImage from '$lib/components/shared/PosterImage.svelte';
	import StatusBadge from '$lib/components/shared/StatusBadge.svelte';
	import InlineField from '$lib/components/shared/InlineField.svelte';
	import TrackTitleSearch from '$lib/components/match/TrackTitleSearch.svelte';
	import TrackStageRow from '$lib/components/jobs/TrackStageRow.svelte';
	import TrackRipRow from '$lib/components/jobs/TrackRipRow.svelte';
	import { isMakemkvRipDisc, showsRipRow } from '$lib/jobs/rip-progress';
	import { jobLive } from '$lib/stores/job-live.svelte';
	import { showsStageLine, waitingForFiles } from '$lib/jobs/staging';
	import TrackCategorySelect from '$lib/components/jobs/TrackCategorySelect.svelte';
	import EditionField from '$lib/components/jobs/EditionField.svelte';
	import FilenameEditor from '$lib/components/jobs/FilenameEditor.svelte';
	import EpisodeNumberField from '$lib/components/jobs/EpisodeNumberField.svelte';
	import { updateTrack } from '$lib/api/jobs';
	import { errorMessage } from '$lib/utils/errors';
	import { formatFps } from '$lib/transcode/fps';
	import { tickHeading } from '$lib/jobs/rip-mode';
	import { tickMeaning, tickTitle } from '$lib/jobs/rip-plan';
	import { trackSizeLabel } from '$lib/jobs/track-fields';
	import { formatTrackLength } from '$lib/utils/format';
	import { editionEdited, editionLocked } from '$lib/jobs/edition';
	import { isManual } from '$lib/jobs/provenance';
	import { whenCutOff } from '$lib/ui/when-cut-off';
	import { isAdmin } from '$lib/stores/auth';
	import type { Snippet } from 'svelte';
	import type { JobView, NamingPreviewItem, TrackView } from '$lib/types/api.gen';
	import { titleWithYear, toneClass } from '$lib/jobs/title-class';
	import { episodeEdit } from '$lib/jobs/track-edit';
	import RowChips from '$lib/components/jobs/RowChips.svelte';
	import type { MusicTrackRow } from '$lib/music/tracks';
	import { NOT_LISTED_LABEL, type TitleClassLabel } from '$lib/jobs/title-class';
	import { categoryText, nonEpisode, type RowChip } from '$lib/jobs/review-rows';

	interface Props {
		job: JobView;
		track: TrackView;
		/** What the classifier made of this title, or null for a plain one. */
		classLabel: TitleClassLabel | null;
		/** Angle, 3D, unrippable: what tells this title from the others on the disc. */
		chips?: RowChip[];
		/** The title is one version of a film the disc holds more than once: an admin can name it. */
		nameable?: boolean;
		preview: NamingPreviewItem | undefined;
		tracksAreSeries: boolean;
		editing: boolean;
		ontoggleedit: () => void;
		oncloseedit: () => void;
		/** Saves the include toggle; resolves once the job has been reloaded, whether the save worked or not. */
		onexcludedchange: (trackId: string, excluded: boolean) => void | Promise<void>;
		/** Why this track's last include toggle failed, or null. */
		excludeError?: string | null;
		ontitleapplied: () => void;
		/** A CD's stored song titles, one row per track number. */
		musicTracks?: MusicTrackRow[];
		canEditSongs?: boolean;
		onsongsave?: (index: number, raw: string) => Promise<void>;
		/** A failed staging copy was re-queued. */
		onstageretried: () => void;
		/** Asks to cancel this title's rip (the table confirms it). */
		oncancelrip?: () => void;
		/** This title's rip cancel is in flight. */
		cancellingRip?: boolean;
		/** A field of the track was saved from the row (its category, edition name or episode): reload the job. */
		ontrackedited: () => void | Promise<void>;
		/** Before the rip starts the category is picked here; once it starts the row shows rip and transcode status. */
		phase: 'review' | 'live';
		/** Shown in the Title cell under the name. */
		note?: Snippet;
		/** A CD's or data disc's flat table has no Category column. */
		categoryColumn?: boolean;
		/** A film's table names each version in an Edition column after Title. */
		editionColumn?: boolean;
	}

	let {
		job,
		track,
		classLabel,
		chips = [],
		nameable = false,
		preview,
		tracksAreSeries,
		editing,
		ontoggleedit,
		oncloseedit,
		onexcludedchange,
		excludeError = null,
		ontitleapplied,
		musicTracks = [],
		canEditSongs = false,
		onsongsave,
		onstageretried,
		oncancelrip,
		cancellingRip = false,
		ontrackedited,
		phase,
		note,
		categoryColumn = true,
		editionColumn = false
	}: Props = $props();

	// A CD's audio row is titled by its song (the title {track_title} naming
	// uses), edited in place; every other row keeps the title search.
	let isSongRow = $derived(job.disc_type === 'cd' && track.kind === 'audio_track');
	// The output category is a video title's: a CD track, a data dump or a disc image has no extras routing.
	let showsCategory = $derived(track.kind === 'video_title');

	let meaning = $derived(tickMeaning(track, job));
	let live = $derived(phase === 'live');
	let category = $derived(
		categoryText({ category: track.category ?? null, versionName: null, titleClass: track.title_class ?? null }, false)
	);
	// An admin numbers an episode until the rip starts; an extra keeps its role instead.
	let episodeEditable = $derived(
		$isAdmin && !live && !nonEpisode({ role: track.role ?? null, episodeNumber: track.episode_number ?? null })
	);
	// Why the last episode save failed, kept with the episode the track had then: a new edit, or the
	// track's saved episode changing, drops it; a reload that leaves the episode as it was keeps it.
	let episodeFailure = $state.raw<{ episode: number | null; message: string } | null>(null);
	let episodeError = $derived(
		episodeFailure && episodeFailure.episode === (track.episode_number ?? null) ? episodeFailure.message : null
	);

	async function saveEpisode(episode: number | null) {
		episodeFailure = null;
		try {
			await updateTrack(job.id, track.id, episodeEdit(episode));
			await ontrackedited();
		} catch (e) {
			episodeFailure = {
				episode: track.episode_number ?? null,
				message: errorMessage(e, 'Could not save the episode')
			};
		}
	}

	// `checked={!track.excluded}` writes the input only when the value changes,
	// and a failed save reloads the same value, so the box would keep the
	// user's click. Once the save and reload settle, put the server's value back.
	async function toggleIncluded(e: Event) {
		const box = e.currentTarget as HTMLInputElement;
		await onexcludedchange(track.id, !box.checked);
		box.checked = !track.excluded;
	}
</script>

<!-- An admin opens the title search from the title: a button whose overlay
     covers the cell, so the whole cell stays the click target. -->
{#snippet editTrigger(content: Snippet)}
	{#if $isAdmin}
		<button type="button" class="job-detail-track-title-edit" aria-expanded={editing} onclick={ontoggleedit}
			>{@render content()}</button
		>
	{:else}
		{@render content()}
	{/if}
{/snippet}

{#snippet titleText()}
	<span class="truncate job-detail-track-title-line">
		<span class="job-detail-track-title job-detail-track-title-strong">{track.title}</span>
		{#if track.year}<span class="job-detail-track-year">({track.year})</span>{/if}
	</span>
{/snippet}

{#snippet edition()}
	{#if track.edition || editionEdited(track) || (nameable && $isAdmin)}
		<div class="job-detail-track-category" data-testid="track-edition">
			<EditionField
				jobId={job.id}
				trackId={track.id}
				edition={track.edition}
				edited={editionEdited(track)}
				canEdit={$isAdmin}
				locked={editionLocked(job)}
				onsaved={ontrackedited}
			/>
		</div>
	{/if}
{/snippet}

{#snippet untitledText()}
	<span class="job-detail-track-untitled">{titleWithYear(job.title, job.year)}</span>
{/snippet}

<!-- The labels under the title. A disc title has no title of its own until
     someone names it, so both title layouts carry them. -->
{#snippet pills()}
	<div class="mt-0.5 flex flex-wrap items-center gap-1">
		{#if track.imdb_id}
			<a
				href={idLink(CROSS_REFERENCE_ID, track.imdb_id)}
				target="_blank"
				rel="noopener noreferrer"
				class="badge badge-imdb job-detail-track-imdb-badge">{idLabel(CROSS_REFERENCE_ID)}</a
			>
		{/if}
		<RowChips {chips} />
		{#if classLabel}
			<span class="chip chip-sm {toneClass(classLabel)}" data-testid="track-class-label">{classLabel.text}</span>
		{/if}
	</div>
{/snippet}

<tr class="table-row" data-disabled={track.excluded}>
	<td class="table-cell" data-label="#">{track.index}</td>
	{#if isSongRow}
		<td class="table-cell" data-label="Name">
			<InlineField
				label="Track {track.index} title"
				value={musicTracks[track.index - 1]?.rawTitle ?? ''}
				canEdit={canEditSongs}
				onsave={(raw) => onsongsave?.(track.index, raw)}
			/>
			{@render note?.()}
		</td>
	{:else}
		<td
			class="table-cell has-tooltip {$isAdmin ? 'job-detail-track-title-cell' : ''}"
			data-label="Title"
			use:whenCutOff={track.title}
		>
			{#if track.title}
				<div class="flex items-center gap-1.5">
					{#if track.poster_url}
						<PosterImage url={track.poster_url} class="job-detail-track-poster" />
					{/if}
					<div>
						{@render editTrigger(titleText)}
						{@render pills()}
					</div>
				</div>
			{:else}
				{@render editTrigger(untitledText)}
				{@render pills()}
			{/if}
			{#if note}
				<!-- Above the title-search overlay, so the note's own buttons take the click. -->
				<div class="job-detail-track-note">{@render note()}</div>
			{/if}
			{#if !editionColumn}{@render edition()}{/if}
		</td>
	{/if}
	{#if editionColumn}
		<td class="table-cell" data-label="Edition">{@render edition()}</td>
	{/if}
	{#if tracksAreSeries}
		<td class="table-cell" data-label="Episode">
			{#if preview?.output_name}
				<!-- A session names the track: the generated name is the episode. -->
				<span class="mono job-detail-track-generated">{preview.output_name}</span>
			{:else if episodeEditable}
				<EpisodeNumberField
					number={track.episode_number ?? null}
					name={track.episode_name ?? null}
					label="Episode number of track {track.index}"
					disabled={track.excluded}
					onchange={saveEpisode}
					oninput={() => (episodeFailure = null)}
				/>
				{#if episodeError}<span class="field-error" role="alert">{episodeError}</span>{/if}
			{:else if track.episode_number != null}
				<span class="job-detail-track-title job-detail-track-title-strong">{track.episode_number}</span>
				{#if track.episode_name}
					<span class="ml-1.5 job-detail-track-episode-name">{track.episode_name}</span>
				{/if}
			{:else}
				<span class="job-detail-track-faint">-</span>
			{/if}
		</td>
	{/if}
	{#if categoryColumn}
		<td class="table-cell" data-label="Category">
			<!-- Only a video title has one: a CD's song, a data dump or a disc image has no extras routing. -->
			{#if showsCategory && $isAdmin && !live}
				<TrackCategorySelect jobId={job.id} {track} isTv={job.media_type === 'tv'} onsaved={ontrackedited} />
			{:else if showsCategory && category}
				<span class="job-detail-track-secondary">{category}</span>
			{/if}
		</td>
	{/if}
	<td
		class="truncate table-cell mono job-detail-track-filename"
		data-label="Filename"
		title={preview?.output_name ?? ''}
	>
		{#if preview?.output_name}
			<FilenameEditor
				jobId={job.id}
				trackId={track.id}
				trackIndex={track.index}
				name={preview.output_name}
				custom={isManual(track.identity_provenance, 'custom_filename')}
				canEdit={$isAdmin && !isSongRow}
				onsaved={ontrackedited}
			/>
			{#if track.custom_filename}
				<span class="ml-1 badge badge-sm badge-warning">custom</span>
			{/if}
		{:else}
			<span class="job-detail-track-faint">{track.excluded ? 'excluded' : '-'}</span>
		{/if}
	</td>
	<td class="table-cell" data-label="Length">
		{#if track.duration_seconds != null}
			{formatTrackLength(track.duration_seconds)}
		{:else if track.expected_duration_seconds != null}
			<span class="job-detail-track-faint">~{formatTrackLength(track.expected_duration_seconds)}</span>
		{:else}-{/if}
	</td>
	<td class="table-cell job-detail-track-secondary" data-label="Size">{trackSizeLabel(track)}</td>
	<td class="table-cell" data-label={tickHeading(job)}>
		{#if $isAdmin}
			<input
				type="checkbox"
				checked={!track.excluded}
				onchange={toggleIncluded}
				title={track.unrippable ? NOT_LISTED_LABEL : tickTitle(meaning)}
				disabled={meaning === 'not-ripped' || track.unrippable}
				class="job-detail-track-checkbox"
			/>
			{#if excludeError}<span class="field-error job-detail-track-exclude-error" role="alert">{excludeError}</span>{/if}
		{:else}
			<span class="job-detail-track-untitled">{track.excluded ? 'Excluded' : 'Included'}</span>
		{/if}
	</td>
	{#if live}
		<td class="table-cell" data-label="Rip status">
			<span class="flex items-center gap-1">
				<StatusBadge status={track.status} />
				{#if track.attempts > 1}
					<span class="job-detail-track-attempts" title="Rip attempts">x{track.attempts}</span>
				{/if}
				{#if $isAdmin && track.can_cancel_rip && oncancelrip}
					<button type="button" onclick={oncancelrip} disabled={cancellingRip} class="btn btn-danger btn-sm">
						{cancellingRip ? 'Cancelling...' : 'Cancel'}
					</button>
				{/if}
			</span>
		</td>
		<!-- Transcode outcome (— when no transcode task yet) -->
		<td class="table-cell" data-label="Transcode">
			{#if waitingForFiles(track)}
				<span class="job-detail-track-faint" title="The encode starts once the staged copy is ready"
					>Waiting for files</span
				>
			{:else if track.transcode_status}
				<span class="flex items-center gap-1">
					<StatusBadge status={track.transcode_status} />
					{#if track.transcode_status === 'in_progress' && track.transcode_fps != null}
						<span class="job-detail-track-faint" title="Encoder frame rate"
							>{formatFps(track.transcode_fps, track.transcode_avg_fps)}</span
						>
					{/if}
				</span>
			{:else}
				<span class="job-detail-track-faint">-</span>
			{/if}
		</td>
	{/if}
</tr>
{#if track.status === 'failed' && track.last_error}
	<tr>
		<td colspan="99" class="table-cell job-detail-track-error" data-label="">
			<span class="job-detail-error-strong">Error:</span>
			{track.last_error}
		</td>
	</tr>
{/if}
<!-- The live rip feed (job rip sample and per-track samples) is filled by the page's StageRail watch. -->
{#if showsRipRow(job, track, jobLive.get(job.id).rip?.trackId ?? null)}
	<TrackRipRow jobId={job.id} trackId={track.id} attempts={track.attempts} video={isMakemkvRipDisc(job)} />
{/if}
{#if track.stage && showsStageLine(track.stage)}
	<TrackStageRow jobId={job.id} trackId={track.id} stage={track.stage} onretried={onstageretried} />
{/if}
{#if editing && !isSongRow}
	<tr>
		<td colspan="99" class="table-cell" data-label="">
			<TrackTitleSearch
				jobId={job.id}
				{track}
				mediaType={job.media_type}
				onapply={ontitleapplied}
				onclose={oncloseedit}
			/>
		</td>
	</tr>
{/if}

<style>
	.job-detail-track-secondary {
		color: var(--color-text-secondary);
	}
	.job-detail-track-title-cell {
		position: relative;
		cursor: pointer;
	}
	.job-detail-track-title-edit {
		padding: 0;
		border: 0;
		background: none;
		font: inherit;
		color: inherit;
		text-align: left;
		cursor: pointer;
	}
	.job-detail-track-title-edit::after {
		content: '';
		position: absolute;
		inset: 0;
	}
	.job-detail-track-title-cell:hover {
		background: var(--color-primary-tint-1);
	}
	/* :global: passed as PosterImage's class prop, landing on its own <img> */
	:global(.job-detail-track-poster) {
		height: 2rem;
		width: 1.25rem;
		border-radius: var(--radius-sm);
		object-fit: cover;
	}
	.job-detail-track-title {
		color: var(--color-text);
	}
	/* One line, cut off with the shared tooltip past this width (phones wrap it instead). */
	.job-detail-track-title-line {
		display: block;
		max-width: 24rem;
	}
	.job-detail-track-title-strong {
		font-weight: 500;
	}
	.job-detail-error-strong {
		font-weight: 600;
	}
	.job-detail-track-year {
		color: var(--color-text-faint);
	}
	.job-detail-track-imdb-badge {
		position: relative;
		z-index: 1;
		border-radius: 9999px;
		padding: 0.125rem 0.375rem;
		font-size: 9px;
	}
	/* Above the title button's ::after overlay, which covers the whole cell to make it the click target;
	   without this the select cannot be reached. jsdom cannot hit-test, so no test pins it. */
	.job-detail-track-category,
	.job-detail-track-note {
		position: relative;
		z-index: 1;
		margin-top: 0.25rem;
	}
	.job-detail-track-meta-pill {
		border-radius: var(--radius-sm);
		padding: 0.125rem 0.375rem;
		font-size: 9px;
		font-weight: 500;
		background: var(--color-primary-tint-2);
		color: var(--color-text-secondary);
	}
	.job-detail-track-untitled {
		font-size: 0.75rem;
		line-height: 1rem;
		color: var(--color-text-faint);
	}
	.job-detail-track-episode-name {
		font-size: 0.75rem;
		line-height: 1rem;
		color: var(--color-text-muted);
	}
	.job-detail-track-generated {
		font-size: 0.8125rem;
	}
	.job-detail-track-faint {
		color: var(--color-text-faint);
	}
	.job-detail-track-filename {
		max-width: 260px;
		color: var(--color-text-secondary);
	}
	.job-detail-track-checkbox {
		width: 1rem;
		height: 1rem;
		border-radius: var(--radius-sm);
		accent-color: var(--color-primary);
	}
	.job-detail-track-exclude-error {
		display: block;
		margin-top: 0.25rem;
	}
	.job-detail-track-attempts {
		font-size: 10px;
		color: var(--color-text-faint);
	}
	.job-detail-track-error {
		background: var(--color-danger-soft);
		color: var(--color-on-danger-soft);
	}
</style>
