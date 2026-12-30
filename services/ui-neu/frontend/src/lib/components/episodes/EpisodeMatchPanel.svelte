<script lang="ts">
	import Alert from '$lib/components/shared/Alert.svelte';
	import { errorMessage } from '$lib/utils/errors';
	// The Match Episodes tab: which source
	// placed this disc's tracks, how sure it was, and the per-track placement.
	import { untrack } from 'svelte';
	import { MediaQuery } from 'svelte/reactivity';
	import type { ConfigView, JobView, TrackView } from '$lib/types/api.gen';
	import { fetchConfigView } from '$lib/api/config';
	import { clearEpisodeMatch, unpinIdentity } from '$lib/api/identity';
	import { patchJob, updateTrack } from '$lib/api/jobs';
	import { isAdmin } from '$lib/stores/auth';
	import { EpisodeIdentity } from '$lib/stores/episode-identity.svelte';
	import { EpisodeLists } from '$lib/stores/episode-lists.svelte';
	import { MatchRunner } from '$lib/stores/match-runner.svelte';
	import { SeasonList } from '$lib/stores/season-list.svelte';
	import {
		panelState,
		buildRows,
		placedCount,
		failedSources,
		nextInLine,
		pickerOptions,
		parseHandPick,
		placementValue,
		pickedEpisodeName,
		usedEpisodeNumbers,
		PLACEMENT_FIELDS,
		ROLE_OPTIONS,
		type EpisodeRow
	} from '../../episodes/episode-model';
	import { automaticPhrases } from '$lib/episodes/automatic';
	import { activeSource, DISC_MAP_SOURCE, pickerSourceFor, sourceLabel as labelOf } from '$lib/episodes/sources';
	import { switcherSources, type SwitcherSource } from '$lib/episodes/switcher';
	import { inEpisodeOrder } from '$lib/episodes/episode-order';
	import { namesOf } from '$lib/episodes/output-names';
	import {
		heldSeason,
		holdHeadline,
		placementConflict,
		seasonAlternatives,
		type SeasonCandidate
	} from '$lib/episodes/hold';
	import { fillRestForm, previewForm, rerunRequest, type RerunForm } from '$lib/jobs/rerun-form';
	import type { TickEdit } from '$lib/jobs/rip-plan';
	import { shownPct } from '$lib/jobs/high-water';
	import { currentRipSample, jobRipFallback } from '$lib/jobs/rip-progress';
	import { jobLive } from '$lib/stores/job-live.svelte';
	import EpisodeAutomatic from './EpisodeAutomatic.svelte';
	import EpisodeRows from './EpisodeRows.svelte';
	import EpisodeStateAlert from './EpisodeStateAlert.svelte';
	import EpisodeStatusBar from './EpisodeStatusBar.svelte';
	import RerunPanel from './RerunPanel.svelte';
	import SourceSwitcher from './SourceSwitcher.svelte';

	interface Props {
		job: JobView;
		tracks: TrackView[];
		matching?: boolean;
		onsearchseries?: () => void;
		/** Tracks or the match changed here: the owner reloads what it shows of them (the card's tracks table). */
		onchanged?: () => void;
	}
	let { job, tracks, matching = false, onsearchseries, onchanged }: Props = $props();

	// Follow the rip feed while the job rips, so a row being ripped shows its percent.
	$effect(() => jobLive.watch({ id: job.id, status: job.status }));
	const ripAttempts = $derived(new Map(tracks.map((t) => [t.id, t.attempts])));
	// The percent the job page's rip bar draws for the track: its own sample, else the job-level one naming it.
	function ripPct(trackId: string): number | null {
		const current = currentRipSample(jobLive.ripTrack(trackId), ripAttempts.get(trackId) ?? 0);
		if (current) return shownPct(jobLive.ripHighWater(trackId), current.attempts, current.live.pct).pct;
		return jobRipFallback(jobLive.get(job.id).rip, jobLive.ripSendsTrackFigures(job.id), trackId)?.pct ?? null;
	}

	const episodeIdentity = new EpisodeIdentity(() => job.id);
	const identity = $derived(episodeIdentity.identity);
	// The (i) next to a held result's one-line reading: the other reasons.
	let whyOpen = $state(false);
	let loadedFor: string | null = null;
	const phoneQuery = new MediaQuery('(max-width: 639px)', false);

	// The source picked in the switcher, being previewed; null when none is.
	let picked = $state<SwitcherSource | null>(null);
	// No season or disc is assumed: unknown stays empty until the operator picks.
	const NO_RERUN: RerunForm = { source: '', season: null, disc: null, tolerance: null };
	let rerun = $state<RerunForm>({ ...NO_RERUN });
	// The seasons of the picked episode source, else of the picker's source
	// (the per-row season select); null when the list could not load.
	const seasonList = new SeasonList();
	const runner = new MatchRunner({
		jobId: () => job.id,
		placementLabel: () => sourceLabel,
		closeForm: () => (picked = null),
		reload: async () => {
			await reload();
			onchanged?.();
		}
	});
	let clearing = $state(false);
	let unpinning = $state(false);
	// The picker's episode lists by season.
	const episodeLists = new EpisodeLists();
	// A season the operator picked for a row with no episode yet (nothing saved).
	let rowSeason = $state<Record<string, number>>({});
	// A row's last failed save, by track id; shown in its actions slot.
	let rowErrors = $state<Record<string, string>>({});
	// The settings the Automatic line reads; null until loaded (or when they could not load).
	let config = $state<ConfigView | null>(null);
	$effect(() => {
		fetchConfigView()
			.then((c) => (config = c))
			.catch(() => {
				/* the Automatic line is a nicety */
			});
	});

	export async function reload(): Promise<void> {
		if (!job.has_series) return;
		await episodeIdentity.load(job.id);
	}

	// Everything that belongs to one job is dropped when the panel is handed
	// another, so nothing (a preview, an open form, a late response) leaks across.
	function resetForJob() {
		episodeIdentity.reset();
		whyOpen = false;
		picked = null;
		rerun = { ...NO_RERUN };
		runner.reset();
		seasonList.reset();
		episodeLists.reset();
		rowSeason = {};
		rowErrors = {};
	}

	$effect(() => {
		const id = job.id;
		void job.has_series;
		untrack(() => {
			if (loadedFor !== null && loadedFor !== id) resetForJob();
			loadedFor = id;
			reload();
		});
	});

	$effect(() => {
		if (matching) untrack(runner.drop);
	});

	const view = $derived(panelState(job, identity, matching));
	const loading = $derived(!episodeIdentity.loaded && view !== 'noseries' && view !== 'matching');
	const rows = $derived(
		view === 'noseries' ? [] : buildRows(tracks, identity ?? {}, runner.preview, !!job.episodes_unsure)
	);
	const source = $derived(identity ? activeSource(identity) : null);
	const sourceLabel = $derived(source ? labelOf(source) : null);
	const pinned = $derived(!!source && identity?.pin?.episode === source);
	const failed = $derived(identity ? failedSources(identity) : []);
	const conflict = $derived(identity ? placementConflict(identity) : null);
	const showRows = $derived(!loading && view !== 'noseries' && view !== 'unavailable');
	const canAct = $derived($isAdmin && !loading && view !== 'noseries' && view !== 'matching' && view !== 'unavailable');
	const automatic = $derived(config ? automaticPhrases(config, identity, view === 'unsure') : []);

	// The source switcher: every source with its rank and result, the picked one previewing.
	const switcher = $derived(
		switcherSources(
			identity,
			config,
			source,
			picked ? { provider: picked.provider, outcome: runner.preview?.outcomes?.[0] ?? null } : null
		)
	);
	// The picked source is an episode source: its season, disc and tolerance apply.
	const pickedEpisodes = $derived(!!picked && !picked.discMap);

	// Clicking a source previews it: an episode source with the season the
	// applied source guessed (else the job's) and the job's disc; the disc map
	// as it is stored.
	function pickSource(s: SwitcherSource) {
		runner.drop();
		picked = s;
		if (s.discMap) {
			rerun = { ...NO_RERUN, source: s.provider };
			return runner.run({ source: s.provider, apply: false });
		}
		rerun = previewForm(s.provider, ownSeason?.season ?? altSeasons[0]?.season ?? null, job);
		return runner.run(rerunRequest(rerun, false));
	}

	function discardPreview() {
		runner.drop();
		picked = null;
	}

	// Unpin: back to the settings order.
	async function unpin() {
		if (unpinning) return;
		unpinning = true;
		runner.error = null;
		const jobId = job.id;
		try {
			await unpinIdentity(jobId);
			if (job.id !== jobId) return;
			await reload();
			onchanged?.();
		} catch (e) {
			if (job.id === jobId) runner.fail(`Could not unpin ${sourceLabel} (${errorMessage(e, 'error')}).`, unpin);
		} finally {
			unpinning = false;
		}
	}

	// A guess: the season the source guessed and the other seasons the scan
	// fit, shown as facts under the status line; picking a source previews it
	// on the guessed season.
	const ownSeason = $derived(identity && view === 'unsure' ? heldSeason(identity, source, rows.length) : null);
	const altSeasons = $derived<SeasonCandidate[]>(
		identity && view === 'unsure'
			? seasonAlternatives(identity, source, rows.length).filter((a) => a.season !== ownSeason?.season)
			: []
	);
	const seasonName = (n: number) => (n === 0 ? 'Specials' : `Season ${n}`);
	const fitText = (c: SeasonCandidate) => `${seasonName(c.season)} (${c.matches} of ${c.total} titles)`;
	const alsoFits = $derived(altSeasons.map(fitText).join(', '));
	const held = $derived(
		identity && view === 'unsure' ? holdHeadline(identity, source, ownSeason?.season ?? null) : null
	);
	// Clear episodes: forget the match so the placements come off the tracks.
	// Hand-set tracks keep theirs; picking a source brings a match back.
	async function clearEpisodes() {
		if (clearing) return;
		clearing = true;
		runner.error = null;
		const jobId = job.id;
		try {
			const next = await clearEpisodeMatch(jobId);
			if (job.id !== jobId) return;
			episodeIdentity.identity = next;
			discardPreview();
			onchanged?.();
		} catch (e) {
			if (job.id === jobId) runner.fail(`Could not clear the episodes (${errorMessage(e, 'error')}).`, clearEpisodes);
		} finally {
			clearing = false;
		}
	}

	// The episode list behind the per-row picker: the active source's, else the
	// first source that ran and could answer (a nomatch disc still gets a list).
	const pickerSource = $derived(pickerSourceFor(identity, source));

	// The season list follows the picked episode source, else the picker's
	// source. Tracked on identity so a reload retries a list that failed (a
	// loaded one is skipped by its key).
	const seasonsSource = $derived<string | null>(pickedEpisodes ? rerun.source : pickerSource);
	$effect(() => {
		const src = seasonsSource;
		const jobId = job.id;
		void identity;
		if (!src || !canAct) return;
		untrack(() => seasonList.follow(jobId, src));
	});

	// The identity tracks that hold an episode: their saved season is the row's.
	const placed = $derived(
		new Map((identity?.tracks ?? []).filter((t) => t.episode_number != null).map((t) => [t.track_id, t] as const))
	);
	// A row's own season: one picked for it here (not saved until an episode
	// is picked), else its saved one; null when neither is set.
	const savedOrPicked = (row: EpisodeRow): number | null => rowSeason[row.trackId] ?? row.season;
	// The disc's season the rows fall back to: the picked episode source's
	// season when it names one, else the job's; null when none is known.
	const discSeason = $derived(pickedEpisodes && typeof rerun.season === 'number' ? rerun.season : (job.season ?? null));
	// The season a row's list comes from: its own, else the disc's; null when
	// none is known (the disc's season is never assumed).
	const seasonOf = (row: EpisodeRow): number | null => savedOrPicked(row) ?? discSeason;
	// The rows as shown: in episode order by their saved placement, so a row stays put while its season is being
	// picked. Each carries its own season (EpisodeRows falls back to the disc's).
	const shownRows = $derived(
		inEpisodeOrder(rows, (r) => ({ season: r.season ?? job.season ?? null, episode: r.episode })).map((r) => ({
			...r,
			season: savedOrPicked(r)
		}))
	);

	// Every season a row shows gets its episode list, once per job and source.
	// Tracked on identity (through rows) so a reload retries a list that failed.
	$effect(() => {
		const src = pickerSource;
		const jobId = job.id;
		const needed = new Set(rows.map(seasonOf).filter((n): n is number => n != null));
		if (!src || !canAct) return;
		untrack(() => episodeLists.want(jobId, src, needed));
	});

	// The by-hand choices of a shown row (its season already resolved). The
	// roles need no season; the episodes do.
	function optionsFor(row: EpisodeRow) {
		const season = row.season ?? discSeason;
		if (season == null) return ROLE_OPTIONS;
		return pickerOptions(episodeLists.get(season), season, usedEpisodeNumbers(placed.values(), season, row.trackId));
	}

	// The episode an unplaced row's picker opens on: the next free one after the rows above it.
	function suggestFor(row: EpisodeRow): string | null {
		const season = row.season ?? discSeason;
		if (season == null) return null;
		const used = usedEpisodeNumbers(placed.values(), season, row.trackId);
		const next = nextInLine(shownRows, row.trackId, season, episodeLists.get(season), used);
		return next == null ? null : placementValue(season, next);
	}

	// Picking a season saves nothing: it switches the row's episode list, and
	// the season is saved with the episode picked from it.
	function setRowSeason(trackId: string, season: number) {
		rowSeason = { ...rowSeason, [trackId]: season };
	}

	function clearRowSeason(trackId: string) {
		if (!(trackId in rowSeason)) return;
		const { [trackId]: _dropped, ...rest } = rowSeason;
		rowSeason = rest;
	}

	// Every row edit saves at once. A failure shows on the row, which keeps its saved value.
	async function saveTrack(trackId: string, data: Parameters<typeof updateTrack>[2]): Promise<boolean> {
		const { [trackId]: _cleared, ...others } = rowErrors;
		rowErrors = others;
		try {
			await updateTrack(job.id, trackId, data);
		} catch (e) {
			rowErrors = { ...rowErrors, [trackId]: errorMessage(e, 'Could not save') };
			return false;
		}
		await reload();
		onchanged?.();
		return true;
	}

	// A seasonless placement picked back (its value is no list's): saved again
	// as it is, still seasonless and with its name. Any other value saves nothing.
	async function keepSeasonlessPlacement(trackId: string, value: string) {
		const t = placed.get(trackId);
		if (t?.episode_number == null || value !== placementValue(t.season, t.episode_number)) return;
		const data = {
			role: 'episode' as const,
			season: null,
			episode_number: t.episode_number,
			episode_name: t.episode_name ?? null
		};
		if (await saveTrack(trackId, data)) clearRowSeason(trackId);
	}

	// Not placed: no placement, as the operator's, so no source places the track again until Revert.
	const NOT_PLACED = { role: null, season: null, episode_number: null, episode_number_end: null, episode_name: null };

	async function setByHand(trackId: string, value: string) {
		if (value === '') {
			if (await saveTrack(trackId, NOT_PLACED)) clearRowSeason(trackId);
			return;
		}
		const pick = parseHandPick(value);
		if (!pick) return keepSeasonlessPlacement(trackId, value);
		if ('role' in pick) return saveTrack(trackId, { role: pick.role });
		const row = rows.find((r) => r.trackId === trackId);
		const listSeason = row ? seasonOf(row) : null;
		const list = listSeason == null ? [] : episodeLists.get(listSeason);
		const name = pickedEpisodeName(list, listSeason, pick.season, pick.episode);
		const data = { role: 'episode' as const, season: pick.season, episode_number: pick.episode, episode_name: name };
		if (await saveTrack(trackId, data)) clearRowSeason(trackId);
	}

	// Fill the rest: preview the source over the tracks not set by hand (the
	// backend keeps each hand-set track and reserves its episode), picked in the
	// switcher so its options and Pin and apply are at hand. Offered once a
	// track is set by hand and another is not, however the others were placed.
	const canFill = $derived(!!pickerSource && rows.some((r) => r.handSet) && rows.some((r) => !r.handSet));
	function fillTheRest() {
		const src = switcher.find((s) => s.provider === pickerSource);
		if (!src) return;
		runner.drop();
		picked = src;
		rerun = fillRestForm(src.provider, job, rows);
		return runner.run(rerunRequest(rerun, false));
	}

	// The preview on screen: its source's label, and the output names applying it gives (null when it names none).
	const previewLabel = $derived(runner.preview && picked ? picked.label : null);
	const previewNames = $derived(
		runner.preview?.names && Object.keys(runner.preview.names).length ? namesOf(runner.preview.names) : null
	);

	// Revert drops what was set by hand on the row: its placement, its output name, or both.
	async function revert(trackId: string) {
		const row = rows.find((r) => r.trackId === trackId);
		const fields = [...(row?.handSet ? PLACEMENT_FIELDS : []), ...(row?.nameSet ? (['custom_filename'] as const) : [])];
		if (fields.length && (await saveTrack(trackId, { revert_fields: fields }))) clearRowSeason(trackId);
	}

	// An output name typed on a row becomes the track's own; an emptied one goes back to the template's.
	async function rename(trackId: string, text: string) {
		const name = text.trim();
		await saveTrack(trackId, name ? { custom_filename: name } : { revert_fields: ['custom_filename'] });
	}
	// Include or leave a track out of the transcode output, from the same rows.
	function setExcluded(trackId: string, excluded: boolean) {
		return saveTrack(trackId, { excluded });
	}
	// The same for every track at once, in one save.
	async function setAllExcluded(edits: TickEdit[]): Promise<boolean> {
		runner.error = null;
		const jobId = job.id;
		try {
			await patchJob(jobId, { tracks: edits });
		} catch (e) {
			if (job.id === jobId)
				runner.fail(`Could not update the tracks (${errorMessage(e, 'error')}).`, () => setAllExcluded(edits));
			return false;
		}
		await reload();
		onchanged?.();
		return true;
	}
</script>

{#snippet errorAlert()}
	{#if runner.error}
		<Alert tone="danger" class="episode-panel-error" role="alert">
			<div class="episode-panel-error-row">
				<p class="alert-body">{runner.error}</p>
				<button type="button" class="btn btn-sm" disabled={runner.busy} onclick={runner.retry}>Try again</button>
			</div>
		</Alert>
	{/if}
{/snippet}

<section class="episode-panel" aria-label="Match episodes">
	{#if view === 'noseries'}
		<div class="episode-panel-noseries">
			<p class="episode-panel-noseries-title">Pick the series first</p>
			<p class="episode-panel-text">
				This job is TV, but it has no series identity, so there are no episode lists to match against.
			</p>
			{#if $isAdmin}
				<button type="button" class="btn btn-primary" onclick={() => onsearchseries?.()}>
					Search for the series
				</button>
			{/if}
		</div>
	{:else}
		<EpisodeStatusBar
			{view}
			{loading}
			{sourceLabel}
			showCount={showRows}
			placed={placedCount(rows)}
			total={rows.length}
			exact={view === 'applied' && source === DISC_MAP_SOURCE}
			{pinned}
			onunpin={canAct ? unpin : undefined}
			{unpinning}
		>
			{#snippet actions()}
				{#if canAct && canFill && !runner.preview}
					<button type="button" class="btn btn-sm" disabled={runner.busy} onclick={fillTheRest}>Fill the rest</button>
				{/if}
				{#if canAct && rows.some((r) => r.code !== 'Not placed' && !r.handSet) && !runner.preview}
					<button type="button" class="btn btn-sm" disabled={runner.busy || clearing} onclick={clearEpisodes}
						>{clearing ? 'Clearing...' : 'Clear episodes'}</button
					>
				{/if}
			{/snippet}
		</EpisodeStatusBar>

		{#if showRows}
			<EpisodeAutomatic phrases={automatic} output={episodeIdentity.output} />
		{/if}

		{#if (ownSeason || altSeasons.length > 0) && !loading && !episodeIdentity.loadError}
			<div class="episode-panel-seasons" data-testid="season-fit">
				{#if ownSeason}
					<span class="episode-panel-fit"
						>{seasonName(ownSeason.season)}, {ownSeason.matches} of {ownSeason.total} titles</span
					>
				{/if}
				{#if alsoFits}<span class="episode-panel-text">Also fits {alsoFits}</span>{/if}
			</div>
		{/if}

		{#if view === 'matching'}
			<div class="progress progress-sm">
				<div data-progress-track data-indeterminate="true" class="progress-track">
					<div data-progress-fill class="progress-fill"></div>
				</div>
			</div>
		{/if}

		<EpisodeStateAlert {loading} loadError={episodeIdentity.loadError} {view} {held} {failed} {conflict} bind:whyOpen />

		{#if !loading && view !== 'matching' && switcher.length > 0}
			<SourceSwitcher
				sources={switcher}
				interactive={canAct}
				busy={runner.busy}
				onpick={pickSource}
				bar={canAct && previewLabel
					? {
							changed: rows.filter((r) => r.changed).length,
							kept: rows.filter((r) => r.handSet).length,
							label: previewLabel,
							current: sourceLabel
						}
					: null}
				ondiscard={discardPreview}
				onapply={runner.applyPreview}
			>
				{#snippet options()}
					{#if canAct && pickedEpisodes}
						<RerunPanel
							bind:form={rerun}
							seasons={seasonList.seasons}
							busy={runner.busy}
							onfieldchange={runner.drop}
							onpreview={() => runner.run(rerunRequest(rerun, false))}
						/>
					{/if}
				{/snippet}
				{@render errorAlert()}
			</SourceSwitcher>
		{:else}
			{@render errorAlert()}
		{/if}

		{#if showRows}
			<EpisodeRows
				{job}
				rows={shownRows}
				output={episodeIdentity.output}
				matching={view === 'matching'}
				phone={phoneQuery.current}
				proposedLabel={previewLabel}
				proposedNames={previewNames}
				headerSource={source}
				headerLabel={sourceLabel}
				optionsFor={canAct && !runner.preview ? optionsFor : null}
				{suggestFor}
				seasons={seasonList.seasons}
				panelSeason={discSeason}
				{rowErrors}
				onseason={setRowSeason}
				onpick={setByHand}
				onrename={rename}
				onrevert={revert}
				onexclude={canAct ? setExcluded : undefined}
				onexcludeall={canAct ? setAllExcluded : undefined}
				{ripPct}
			/>
		{/if}
	{/if}

	{#if !$isAdmin}
		<p class="episode-panel-guest">View only. Sign in as an admin to change episodes.</p>
	{/if}
</section>

<style>
	.episode-panel {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
		min-width: 0;
	}
	.episode-panel-seasons {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem;
	}
	.episode-panel-text {
		font-size: 0.875rem;
		color: var(--color-text-secondary);
	}
	.episode-panel-noseries {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 0.5rem;
		padding: 1rem;
		border: 1px dashed var(--color-border-strong);
		border-radius: var(--radius-lg);
	}
	.episode-panel-noseries-title {
		font-weight: 600;
		color: var(--color-text);
	}
	.episode-panel-fit {
		font-size: 0.875rem;
		font-weight: 600;
	}
	/* :global: set on the Alert through its class prop; its row is the notice's content */
	:global(.episode-panel-error) {
		align-items: center;
	}
	.episode-panel-error-row {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem;
		justify-content: space-between;
	}
	.episode-panel-guest {
		font-size: 0.8125rem;
		color: var(--color-text-muted);
	}
</style>
