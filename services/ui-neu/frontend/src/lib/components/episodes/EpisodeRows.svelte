<script lang="ts">
	// The Match Episodes rows: a table on desktop, stacked cards below 640px.
	// Presentational only - the panel owns the data and the saves. A value
	// carries a mark only where it is not the header source's own. With a
	// preview on screen, the table compares the placement now with the
	// previewed source's and shows the output names after the apply.
	import { tick } from 'svelte';
	import { placementMark, proposalCell, type EpisodeRow } from '../../episodes/episode-model';
	import type { OutputNames } from '../../episodes/output-names';
	import { canTick, rowRipState, tickMeaning, tickTitle, type RipMark, type TickEdit } from '$lib/jobs/rip-plan';
	import { NOT_LISTED_LABEL } from '$lib/jobs/title-class';
	import type { JobView, RipInvocation } from '$lib/types/api.gen';
	import InlineField from '../shared/InlineField.svelte';
	import SelectAllBox from '../shared/SelectAllBox.svelte';
	import SeasonSelect from './SeasonSelect.svelte';

	interface Props {
		/** The job the rows belong to: its rip mode, state and minimum title length say what a tick does. */
		job: Pick<JobView, 'rip_method' | 'rip_invocation' | 'status' | 'metadata_json'>;
		rows: EpisodeRow[];
		/** How an auto job reads its disc at Start (its rip plan's mode): what the rip does with an unticked title. */
		autoReads?: RipInvocation;
		/** The session's output names; null when no session is routed. */
		output?: OutputNames | null;
		matching?: boolean;
		phone?: boolean;
		/** Label of the source being previewed; null when no preview is shown. */
		proposedLabel?: string | null;
		/** The output names after applying the preview; null when it names none (no session routed). */
		proposedNames?: OutputNames | null;
		/** The header's source id and label: values from it carry no mark. */
		headerSource?: string | null;
		headerLabel?: string | null;
		/** A row's set-by-hand choices; absent leaves every cell read-only (guest, matching, preview). */
		optionsFor?: ((row: EpisodeRow) => { value: string; label: string }[] | null) | null;
		/** The option an unplaced row's picker opens on, unsaved until picked; null opens on Not placed. */
		suggestFor?: ((row: EpisodeRow) => string | null) | null;
		/** The source's regular seasons for the per-row season select; null when they could not load. */
		seasons?: number[] | null;
		/** The job's season, shown for a row with none of its own; null when unknown. */
		panelSeason?: number | null;
		/** The message of a row's last failed save, by track id. */
		rowErrors?: Record<string, string>;
		onseason?: (trackId: string, season: number) => void;
		/** Save a placement picked on a row; a promise settles once the rows show the outcome. */
		onpick?: (trackId: string, value: string) => unknown;
		onrename?: (trackId: string, name: string) => void | Promise<void>;
		/** Drop what was set by hand on the row (shown only for a row with a hand-set placement or output name). */
		onrevert?: (row: EpisodeRow) => void;
		/** Include or leave out a track; absent shows the state as text. */
		onexclude?: (trackId: string, excluded: boolean) => void;
		/** Save many ticks at once, answering whether they were saved; absent hides the box that does it. */
		onexcludeall?: (edits: TickEdit[]) => Promise<boolean>;
		/** The live rip percent of a track being ripped; null before its first report. */
		ripPct?: (row: EpisodeRow) => number | null;
	}
	let {
		job,
		rows,
		autoReads,
		output = null,
		matching = false,
		phone = false,
		proposedLabel = null,
		proposedNames = null,
		headerSource = null,
		headerLabel = null,
		optionsFor = null,
		suggestFor = null,
		seasons = null,
		panelSeason = null,
		rowErrors = {},
		onseason,
		onpick,
		onrename,
		onrevert,
		onexclude,
		onexcludeall,
		ripPct
	}: Props = $props();

	// The next free episode an unplaced row's list jumps to when it opens, set on the select at that moment (a
	// dropdown can only open on its selected option). It is saved by Enter, a click on it, or leaving the editor;
	// Escape drops it. Null while the open list jumped nowhere.
	type Jump = { trackId: string; value: string; select: HTMLSelectElement };
	let jumped: Jump | null = null;
	// Set by the click that opens the list: a browser that reports a pick as a click on the select itself rather than
	// the option sends a second.
	let listOpen = false;
	// The placement saves in flight. A suggestion made meanwhile would come from rows a save is about to change.
	let saving = 0;

	function close() {
		jumped = null;
		listOpen = false;
	}
	// Saves a placement, then puts the select back on the row's placement: the one just saved once the rows have
	// reloaded, or the old one after a failed save (the row shows the failure).
	async function save(trackId: string, value: string, select: HTMLSelectElement) {
		saving += 1;
		try {
			await onpick?.(trackId, value);
		} finally {
			saving -= 1;
		}
		await tick();
		const row = rows.find((r) => r.trackId === trackId);
		if (row) select.value = row.pickValue;
	}
	// Picking saves at once, Not placed ('') included when the row had a placement.
	function pick(row: EpisodeRow, e: Event & { currentTarget: HTMLSelectElement }) {
		const value = e.currentTarget.value;
		close();
		if (value || row.pickValue) void save(row.trackId, value, e.currentTarget);
	}
	function suggestionOf(row: EpisodeRow, options: { value: string }[] | null): string | null {
		if (row.pickValue) return null;
		const suggested = suggestFor?.(row) ?? null;
		return options?.some((o) => o.value === suggested) ? suggested : null;
	}
	// The list is opening (the main button only: any other opens no list): an unplaced row still on Not placed
	// jumps to its suggestion.
	function jump(trackId: string, e: MouseEvent & { currentTarget: HTMLSelectElement }, suggested: string | null) {
		const select = e.currentTarget;
		if (e.button !== 0 || saving > 0 || !suggested || jumped || select.value !== '') return;
		select.value = suggested;
		jumped = { trackId, value: suggested, select };
	}
	/** Save the episode the list jumped to, while its select still holds it. */
	function saveJumped(held: Jump) {
		close();
		if (held.select.value === held.value) void save(held.trackId, held.value, held.select);
	}
	function jumpedKey(e: KeyboardEvent & { currentTarget: HTMLSelectElement }) {
		listOpen = false;
		if (!jumped || (e.key !== 'Enter' && e.key !== 'Escape')) return;
		e.preventDefault();
		if (e.key === 'Enter') return saveJumped(jumped);
		// Escape: back to Not placed, nothing saved.
		e.currentTarget.value = '';
		close();
	}
	function jumpedClick(e: MouseEvent & { currentTarget: HTMLSelectElement }) {
		if (!jumped) return;
		if (e.target instanceof HTMLOptionElement || listOpen) saveJumped(jumped);
		else listOpen = true;
	}
	// Focus moving out of the row whose list jumped saves that episode. Another row losing focus to it does not.
	function saveOnLeave(e: FocusEvent & { currentTarget: HTMLElement }) {
		if (!jumped || !e.currentTarget.contains(jumped.select)) return;
		if (!e.currentTarget.contains(e.relatedTarget as Node | null)) saveJumped(jumped);
	}
	// A placement the current list does not offer (another season's episode)
	// still shows as the selected option instead of falling back to "Not placed".
	function current(row: EpisodeRow, options: { value: string }[] | null): { value: string; label: string } | null {
		if (!row.pickValue || options?.some((o) => o.value === row.pickValue)) return null;
		return { value: row.pickValue, label: [row.code, row.name].filter(Boolean).join(' ') };
	}

	const seasonOf = (row: EpisodeRow) => row.season ?? panelSeason ?? null;
	const MARK_CHIP = { you: 'chip-success', warning: 'chip-warning', info: 'chip-info' } as const;
	const RIP_CHIP: Record<RipMark['tone'], string | null> = { ripping: 'chip', failed: 'chip chip-danger', note: null };
	const ripStateOf = (row: EpisodeRow) =>
		rowRipState(row, job, row.status === 'in_progress' ? (ripPct?.(row) ?? null) : null, autoReads);
	const tickable = $derived(rows.filter((r) => canTick(r, job)).map((r) => ({ id: r.trackId, excluded: r.excluded })));
	const canRevert = (row: EpisodeRow) => !!optionsFor && (row.handSet || row.nameSet);
</script>

{#snippet value(row: EpisodeRow)}
	<span class="episode-rows-code">{row.code}</span>
	{#if row.name}<span class="episode-rows-name">{row.name}</span>{/if}
{/snippet}

{#snippet proposal(p: { code: string; name: string; confidence: number | null })}
	<span class="episode-rows-code">{p.code}</span>
	{#if p.name}<span class="episode-rows-name">{p.name}</span>{/if}
	<span class="chip chip-sm chip-warning">changed</span>
	{#if p.confidence != null}<span class="episode-rows-muted tabular-nums">{p.confidence.toFixed(2)}</span>{/if}
{/snippet}

{#snippet editor(row: EpisodeRow)}
	{@const options = optionsFor?.(row) ?? null}
	{@const extra = current(row, options)}
	{@const suggested = suggestionOf(row, options)}
	<div class="episode-rows-hand" onfocusout={saveOnLeave}>
		<SeasonSelect
			class="episode-rows-season"
			ariaLabel="Season for {row.ref}"
			value={seasonOf(row)}
			{seasons}
			onchange={(v) => typeof v === 'number' && onseason?.(row.trackId, v)}
		/>
		<select
			class="field-control episode-rows-select"
			aria-label="Set placement for {row.ref}"
			value={row.pickValue}
			onchange={(e) => pick(row, e)}
			onmousedown={(e) => jump(row.trackId, e, suggested)}
			onkeydown={jumpedKey}
			onclick={jumpedClick}
		>
			<option value="">Not placed</option>
			{#if extra}<option value={extra.value}>{extra.label}</option>{/if}
			{#each options ?? [] as o (o.value)}
				<option value={o.value}>{o.label}</option>
			{/each}
		</select>
	</div>
{/snippet}

{#snippet placement(row: EpisodeRow)}
	{#if matching}
		<span class="episode-rows-muted">Waiting for matcher</span>
	{:else if phone && proposedLabel && row.changed && row.proposed}
		<div class="episode-rows-placement">
			<s class="episode-rows-old">{@render value(row)}</s>
			{@render proposal(row.proposed)}
		</div>
	{:else if optionsFor && !row.unrippable}
		{@render editor(row)}
	{:else}
		<div class="episode-rows-placement">{@render value(row)}</div>
	{/if}
{/snippet}

<!-- The rip state, then how the placement was reached: the mark, a suggested skip, a repeated episode. -->
{#snippet marks(row: EpisodeRow)}
	{@const mark = matching ? null : placementMark(row, headerSource)}
	{@const rip = ripStateOf(row).mark}
	{#if mark || (row.skip && !matching) || row.duplicateOf || rip}
		<div class="episode-rows-marks">
			{#if rip}
				{@const chip = RIP_CHIP[rip.tone]}
				<span class={chip ? `${chip} chip-sm tabular-nums` : 'episode-rows-muted'} title={rip.title}>{rip.text}</span>
			{/if}
			{#if mark}<span class="chip chip-sm {MARK_CHIP[mark.tone]}" title={mark.title}>{mark.text}</span>{/if}
			{#if row.skip && !matching}
				<span class="chip chip-sm chip-warning" title="{headerLabel ?? 'The source'} suggests skipping this track"
					>skip?</span
				>
			{/if}
			{#if row.duplicateOf}<span class="episode-rows-warn">same episode as {row.duplicateOf}</span>{/if}
		</div>
	{/if}
{/snippet}

{#snippet proposes(row: EpisodeRow, label: string)}
	{@const cell = proposalCell(row, label)}
	{#if cell.kind === 'kept'}
		<span class="episode-rows-placement">
			<span class="chip chip-sm {MARK_CHIP.you}">you</span>
			<span class="episode-rows-muted">kept, set by you</span>
		</span>
	{:else if cell.kind === 'changed'}
		<div class="episode-rows-placement">{@render proposal(cell)}</div>
	{:else if cell.kind === 'same'}
		<span class="episode-rows-placement">
			<span class="episode-rows-muted">same</span>
			{#if cell.confidence != null}<span class="episode-rows-muted tabular-nums">{cell.confidence.toFixed(2)}</span
				>{/if}
		</span>
	{:else}
		<span class="episode-rows-muted">{cell.text}</span>
	{/if}
{/snippet}

{#snippet proposedName(row: EpisodeRow, names: OutputNames)}
	{@const after = names.names.get(row.trackId)}
	{@const renamed = after?.path !== output?.names.get(row.trackId)?.path}
	<div class="episode-rows-output" title={after?.path}>
		{#if after?.prefix}<span class="episode-rows-muted">{after.prefix}</span>{/if}
		<span class="episode-rows-name-value" data-renamed={renamed}>{after?.stem ?? '-'}</span>
	</div>
{/snippet}

{#snippet outputName(row: EpisodeRow)}
	{@const name = output?.names.get(row.trackId)}
	{@const noName = ripStateOf(row).noName}
	{#if noName}
		<span class="episode-rows-muted">{noName}</span>
	{:else if proposedNames}
		{@render proposedName(row, proposedNames)}
	{:else}
		<div class="episode-rows-output" title={name?.path}>
			{#if name?.prefix}<span class="episode-rows-muted">{name.prefix}</span>{/if}
			<InlineField
				label="Output name for {row.ref}"
				value={name?.stem ?? row.customName}
				canEdit={!!optionsFor && !!onrename}
				class="episode-rows-name-value"
				onsave={(text) => onrename?.(row.trackId, text)}
			/>
			{#if row.nameSet}<span class="chip chip-sm {MARK_CHIP.you}">you</span>{/if}
		</div>
	{/if}
{/snippet}

{#snippet include(row: EpisodeRow)}
	<span class="episode-rows-include">
		{#if onexclude}
			<input
				type="checkbox"
				aria-label="Include {row.ref}"
				checked={!row.excluded}
				onchange={(e) => onexclude?.(row.trackId, !e.currentTarget.checked)}
				title={row.unrippable ? NOT_LISTED_LABEL : tickTitle(tickMeaning(row, job))}
				disabled={!canTick(row, job)}
			/>
		{:else}
			<span class="episode-rows-muted">{row.excluded ? 'Excluded' : 'Included'}</span>
		{/if}
	</span>
{/snippet}

{#snippet includeAll(text: string)}
	<span class="episode-rows-include">
		{#if onexcludeall}<SelectAllBox tracks={tickable} label="Include every track" onset={onexcludeall} />{/if}{text}
	</span>
{/snippet}

{#snippet actions(row: EpisodeRow)}
	{#if rowErrors[row.trackId]}
		<span class="field-error" role="alert">Not saved: {rowErrors[row.trackId]}</span>
	{/if}
	{#if canRevert(row)}
		<button type="button" class="btn btn-ghost btn-sm episode-rows-revert" onclick={() => onrevert?.(row)}
			>Revert</button
		>
	{/if}
{/snippet}

{#if phone}
	{#if onexcludeall}<div class="episode-rows-muted episode-rows-all">{@render includeAll('Include all')}</div>{/if}
	<ul class="episode-rows-cards">
		{#each rows as row (row.trackId)}
			<li class="episode-rows-card">
				<div class="episode-rows-card-head">
					{@render include(row)}
					<span class="episode-rows-ref">{row.ref}</span>
					<span class="episode-rows-muted tabular-nums">{row.length}</span>
					<span class="episode-rows-card-actions">{@render actions(row)}</span>
				</div>
				{@render placement(row)}
				{@render marks(row)}
				{@render outputName(row)}
			</li>
		{/each}
	</ul>
{:else}
	<div class="overflow-x-auto">
		<table class="table table-compact episode-rows-table">
			<thead>
				<tr>
					<th class="table-header">{@render includeAll('Include')}</th>
					{#if proposedLabel}
						<th class="table-header">Placement now</th>
						<th class="table-header">{proposedLabel} proposes</th>
						<th class="table-header">Output name after apply</th>
					{:else}
						<th class="table-header">Placement</th>
						<th class="table-header">Match</th>
						<th class="table-header">Output name</th>
					{/if}
					<th class="table-header">Track</th>
					<th class="table-header">Length</th>
					<th class="table-header table-right"><span class="sr-only">Actions</span></th>
				</tr>
			</thead>
			<tbody>
				{#each rows as row (row.trackId)}
					<tr class="table-row">
						<td class="table-cell">{@render include(row)}</td>
						<td class="table-cell episode-rows-wide">
							{@render placement(row)}
							{#if proposedLabel}{@render marks(row)}{/if}
						</td>
						{#if proposedLabel}
							<td class="table-cell" data-changed={row.changed}>{@render proposes(row, proposedLabel)}</td>
						{:else}
							<td class="table-cell">{@render marks(row)}</td>
						{/if}
						<td class="table-cell episode-rows-wide">{@render outputName(row)}</td>
						<td class="table-cell episode-rows-ref">{row.ref}</td>
						<td class="table-cell tabular-nums">{row.length}</td>
						<td class="table-cell table-right">{@render actions(row)}</td>
					</tr>
				{/each}
			</tbody>
		</table>
	</div>
	{#if optionsFor && headerLabel}
		<p class="episode-rows-legend">
			Unmarked values are {headerLabel}'s. Click a placement or a name to change it. Changes save as you go; Revert puts
			the source value back.
		</p>
	{/if}
{/if}

<style>
	.episode-rows-table {
		width: 100%;
	}
	.episode-rows-wide {
		min-width: 12rem;
	}
	.episode-rows-ref {
		font-family: var(--font-mono);
		font-size: 0.8125rem;
	}
	.episode-rows-placement {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		column-gap: 0.375rem;
		min-width: 0;
	}
	.episode-rows-code {
		font-weight: 700;
	}
	.episode-rows-name {
		color: var(--color-text-secondary);
	}
	.episode-rows-old {
		display: flex;
		flex-wrap: wrap;
		column-gap: 0.375rem;
		color: var(--color-text-muted);
	}
	.episode-rows-marks,
	.episode-rows-include,
	.episode-rows-output {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.25rem 0.375rem;
		min-width: 0;
	}
	.episode-rows-output {
		flex-wrap: nowrap;
		font-family: var(--font-mono);
		font-size: 0.75rem;
	}
	/* :global: forwarded through InlineField's class prop */
	.episode-rows-output :global(.episode-rows-name-value) {
		flex: 1 1 auto;
		min-width: 0;
		overflow-wrap: anywhere;
	}
	span[data-renamed='true'] {
		color: var(--color-accent-4);
	}
	.episode-rows-warn {
		font-size: 0.75rem;
		color: var(--color-warning);
	}
	td[data-changed='true'] {
		background: var(--color-warning-soft);
	}
	.episode-rows-hand {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.375rem;
		min-width: 0;
	}
	.episode-rows-select {
		min-width: 0;
		max-width: 16rem;
	}
	/* :global: forwarded through SeasonSelect's class prop onto its own select */
	.episode-rows-hand :global(.episode-rows-season) {
		min-width: 0;
		max-width: 8rem;
	}
	.episode-rows-card .episode-rows-select {
		flex: 1 1 100%;
		max-width: none;
		min-height: 2.75rem;
	}
	/* :global: forwarded through SeasonSelect's class prop onto its own select */
	.episode-rows-card :global(.episode-rows-season) {
		flex: 1 1 100%;
		max-width: none;
		min-height: 2.75rem;
	}
	.episode-rows-card .episode-rows-revert {
		min-height: 2.75rem;
	}
	.episode-rows-muted {
		color: var(--color-text-muted);
		font-size: 0.8125rem;
	}
	.episode-rows-legend {
		font-size: 0.75rem;
		color: var(--color-text-muted);
	}
	.episode-rows-cards {
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
	}
	/* lines the box up with the ones in the cards below */
	.episode-rows-all {
		padding: 0 0.75rem;
	}
	.episode-rows-card {
		display: flex;
		flex-direction: column;
		gap: 0.375rem;
		min-width: 0;
		padding: 0.625rem 0.75rem;
		border: 1px solid var(--color-border);
		border-radius: var(--radius-md);
		background: var(--color-surface-raised);
	}
	.episode-rows-card-head {
		display: flex;
		align-items: center;
		gap: 0.5rem;
	}
	.episode-rows-card-actions {
		display: flex;
		align-items: center;
		gap: 0.375rem;
		margin-left: auto;
	}
</style>
