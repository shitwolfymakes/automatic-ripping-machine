<script lang="ts">
	import Alert from '$lib/components/shared/Alert.svelte';
	import type { JobView, TrackView } from '$lib/types/api.gen';
	import { patchJob } from '$lib/api/jobs';
	import EditionField from '$lib/components/jobs/EditionField.svelte';
	import { errorMessage } from '$lib/utils/errors';
	import { formatTrackDuration } from '$lib/utils/format';
	import { EDITION_HELP, editionEdited, editionLocked } from '$lib/jobs/edition';
	import { tickHeading } from '$lib/jobs/rip-mode';
	import { tickMeaning } from '$lib/jobs/rip-plan';
	import { NOT_LISTED_LABEL } from '$lib/jobs/title-class';
	import {
		allVersionsLine,
		angleChoices,
		choiceEdits,
		foldedChoice,
		keepAllLabel,
		keepAllLine,
		otherMembers,
		tickedMembers,
		versionChips,
		versionLine,
		viewChoices,
		type VersionMember,
		type VersionSet,
		type View
	} from '$lib/jobs/version-sets';

	interface Props {
		job: JobView;
		set: VersionSet;
		tracks: TrackView[];
		/** An admin may change the choice; anyone else reads it. */
		canEdit: boolean;
		onrefresh?: () => void;
	}
	let { job, set, tracks, canEdit, onrefresh }: Props = $props();

	let busy = $state(false);
	let error = $state<string | null>(null);
	// "Keep more than one" is view state: a set with two or more ticked opens in it.
	let multiOn = $state(false);

	// The choice the last save stored, until the reload brings the set that shows it: a choice made before then
	// builds on it, not on the ticks this set still holds.
	let saved = $state.raw<{ set: VersionSet; ids: string[] } | null>(null);
	// Counts the choices that were not stored: a failed save, a fold that changes nothing. A radio or a tick box
	// keeps the choice it was given whether or not it was stored, so the controls are drawn again from the stored
	// ticks after each one.
	let redraws = $state(0);

	let ticked = $derived(tickedMembers(set));
	let keptIds = $derived(saved?.set === set ? saved.ids : ticked.map(idOf));
	// Every member ticked is the "All versions" pick, which stands in single mode too.
	let allTicked = $derived(ticked.length === set.members.length);
	let multi = $derived(multiOn || (ticked.length > 1 && !allTicked));
	let current = $derived<VersionMember | null>(ticked[0] ?? null);
	let anchor = $derived(current ?? set.members[0]);
	let views = $derived(viewChoices(set, anchor));
	let angles = $derived(angleChoices(set, anchor));
	let others = $derived(otherMembers(set));
	let hasAxes = $derived(views.length > 1 || angles.length > 1);
	let has3d = $derived(set.members.some((m) => m.view === '3d'));
	let onGrid = $derived(current !== null && !allTicked && !others.includes(current));
	// The kept versions lead the table; the rest follow in the set's order.
	let ordered = $derived([...ticked, ...set.members.filter((m) => m.row.excluded)]);
	// Edition names matter once several versions reach the files.
	let showEditions = $derived(ticked.length > 1);
	// A pair's Keep both row already keeps more than one.
	let offerMulti = $derived(set.members.length > 2);

	function idOf(member: VersionMember): string {
		return member.row.trackId as string;
	}

	function trackOf(member: VersionMember): TrackView | undefined {
		return tracks.find((t) => t.id === member.row.trackId);
	}

	function locked(member: VersionMember): boolean {
		const track = trackOf(member);
		return !canEdit || busy || member.row.unrippable || (!!track && tickMeaning(track, job) === 'not-ripped');
	}

	async function save(chosenIds: string[]) {
		busy = true;
		error = null;
		try {
			await patchJob(job.id, { tracks: choiceEdits(set, chosenIds) });
			saved = { set, ids: chosenIds };
			onrefresh?.();
		} catch (e) {
			error = errorMessage(e, 'Failed to save the choice');
			redraws += 1;
		} finally {
			busy = false;
		}
	}

	function choose(member: VersionMember) {
		save([idOf(member)]);
	}

	function toggleMember(member: VersionMember, on: boolean) {
		const ids = keptIds.filter((id) => id !== idOf(member));
		save(on ? [...ids, idOf(member)] : ids);
	}

	function chooseAll() {
		save(set.members.map(idOf));
	}

	// Unticking "All versions" in checkbox mode keeps the main version.
	function toggleAll(on: boolean) {
		save(on ? set.members.map(idOf) : [idOf(set.members[0])]);
	}

	// Going back to one choice keeps the first ticked version that can change; every one locked stays as is.
	function toggleMulti(on: boolean) {
		multiOn = on;
		if (on || keptIds.length < 2 || keptIds.length === set.members.length) return;
		const folded = foldedChoice(set, keptIds, locked);
		if (folded.length < keptIds.length) save(folded);
		else redraws += 1;
	}

	function viewText(view: View): string {
		return view === '3d' ? '3D' : '2D';
	}

	function label(member: VersionMember): string {
		return `#${member.row.index} ${[...versionChips(set, member), versionLine(set, member)].join(' ')}`;
	}

	const groupName = $derived(`set-${set.pickRef}`);
	// Keep all cannot keep a version that cannot be ticked.
	let allLocked = $derived(set.members.some(locked));
	const ALL_LOCKED_TITLE = 'One of the versions cannot be ticked, so they cannot all be kept.';
</script>

{#snippet pick(member: VersionMember)}
	{#if member.row.unrippable}
		<span class="review-tracks-table-muted">Can't rip</span>
	{:else if multi}
		<input
			type="checkbox"
			aria-label={label(member)}
			checked={!member.row.excluded}
			disabled={locked(member)}
			onchange={(e) => toggleMember(member, e.currentTarget.checked)}
		/>
	{:else}
		<input
			type="radio"
			name="{groupName}-pick"
			aria-label={label(member)}
			checked={!allTicked && current === member}
			disabled={locked(member)}
			onchange={() => choose(member)}
		/>
	{/if}
{/snippet}

{#snippet memberRow(member: VersionMember)}
	<tr class="table-row" data-selected={!member.row.excluded} data-testid="version-member">
		<td class="table-cell">
			<div class="flex flex-wrap items-center gap-1.5">
				<span class="mono review-tracks-table-faint">#{member.row.index}</span>
				{#each versionChips(set, member) as chip (chip)}
					<span class="badge badge-sm badge-info">{chip}</span>
				{/each}
				<span class="review-tracks-table-title">{versionLine(set, member)}</span>
			</div>
			{#if member.row.classLabel}
				<div class="mt-0.5"><span class="badge badge-sm">{member.row.classLabel.text}</span></div>
			{/if}
			{#if showEditions && !member.row.excluded}
				<div class="mt-1" data-testid="version-edition">
					<EditionField
						jobId={job.id}
						trackId={idOf(member)}
						edition={trackOf(member)?.edition}
						edited={editionEdited(trackOf(member))}
						{canEdit}
						locked={editionLocked(job)}
						onsaved={onrefresh}
					/>
				</div>
			{/if}
		</td>
		<td class="table-cell review-tracks-table-secondary">{formatTrackDuration(member.row.durationSeconds)}</td>
		<td class="table-cell mono review-tracks-table-secondary">{member.row.sizeLabel}</td>
		<td class="table-cell">{@render pick(member)}</td>
		<td class="table-cell mono">
			<div class="review-tracks-table-secondary">{member.row.sourceRef}</div>
			{#if member.row.unrippable}
				<div class="review-tracks-table-muted">{NOT_LISTED_LABEL}</div>
			{/if}
		</td>
	</tr>
{/snippet}

{#snippet axis(legend: string, name: string, choices: { text: string; target: VersionMember; checked: boolean }[])}
	<fieldset class="version-set-group">
		<legend class="version-set-legend">{legend}</legend>
		{#each choices as { text, target, checked } (text)}
			<label class="version-set-item">
				<input
					type="radio"
					name="{groupName}-{name}"
					aria-label={text}
					{checked}
					disabled={locked(target)}
					onchange={() => choose(target)}
				/>
				<span>{text}</span>
			</label>
		{/each}
	</fieldset>
{/snippet}

<div class="version-set" data-testid="version-set-choice">
	<div>
		<h5 class="eyebrow">Which version of the film to keep</h5>
		<p class="field-help">Keep all of them, or pick a view and an angle, or one of the other versions.</p>
	</div>
	{#key redraws}
		<div class="overflow-x-auto review-tracks-table-scroll">
			<table class="table review-tracks-table version-set-table">
				<colgroup>
					<!-- The title-group grid without its # and Category columns. -->
					<col class="version-set-col-title" />
					<col class="version-set-col-length" />
					<col class="version-set-col-size" />
					<col class="version-set-col-rip" />
					<col class="version-set-col-source" />
				</colgroup>
				<thead>
					<tr>
						<th class="table-header">Title</th>
						<th class="table-header">Length</th>
						<th class="table-header">Size</th>
						<th class="table-header">{tickHeading(job)}</th>
						<th class="table-header">Source</th>
					</tr>
				</thead>
				<tbody>
					{#each ordered as member (idOf(member))}
						{@render memberRow(member)}
					{/each}
					<tr class="table-row" data-selected={allTicked} data-testid="version-all">
						<td class="table-cell">
							<div class="review-tracks-table-title">{keepAllLine(set, tracks)}</div>
							<div class="review-tracks-table-muted">{allVersionsLine(set)}</div>
						</td>
						<td class="table-cell"></td>
						<td class="table-cell"></td>
						<td class="table-cell">
							<input
								type={multi ? 'checkbox' : 'radio'}
								name={multi ? undefined : `${groupName}-pick`}
								aria-label={keepAllLabel(set)}
								checked={allTicked}
								disabled={allLocked}
								title={allLocked ? ALL_LOCKED_TITLE : undefined}
								onchange={(e) => (multi ? toggleAll(e.currentTarget.checked) : chooseAll())}
							/>
						</td>
						<td class="table-cell"></td>
					</tr>
				</tbody>
			</table>
		</div>
		{#if showEditions}
			<p class="field-help">{EDITION_HELP}</p>
		{/if}
		{#if !multi && hasAxes}
			<!-- Quick switches across the grid: a view keeps the current angle, an angle keeps the current view. -->
			{#if views.length > 1}
				{@render axis(
					'View',
					'view',
					views.map(({ value, target }) => ({
						text: viewText(value),
						target,
						checked: onGrid && anchor.view === value
					}))
				)}
			{/if}
			{#if angles.length > 1}
				{@render axis(
					'Angle',
					'angle',
					angles.map(({ value, target }) => ({ text: `Angle ${value}`, target, checked: onGrid && anchor === target }))
				)}
			{/if}
		{/if}

		{#if offerMulti}
			<label class="version-set-item">
				<input
					type="checkbox"
					aria-label="Keep more than one"
					checked={multi}
					disabled={!canEdit || busy}
					onchange={(e) => toggleMulti(e.currentTarget.checked)}
				/>
				<span>Keep more than one</span>
				{#if multi}<span class="field-help">Tick every version to keep.</span>{/if}
			</label>
		{/if}
	{/key}

	{#if has3d}
		<Alert tone="info">3D titles keep their 3D only with a passthrough session.</Alert>
	{/if}
	{#if error}
		<p class="field-error">{error}</p>
	{/if}
</div>

<style>
	.version-set {
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
	}
	.version-set-table {
		table-layout: fixed;
	}
	.version-set-col-title {
		width: 50%;
	}
	.version-set-col-length {
		width: 11%;
	}
	.version-set-col-size {
		width: 10%;
	}
	.version-set-col-rip {
		width: 7%;
	}
	.version-set-col-source {
		width: 22%;
	}
	.version-set-group {
		display: flex;
		flex-wrap: wrap;
		gap: 0.25rem 1rem;
		margin: 0;
		border: 0;
		padding: 0;
		min-width: 0;
	}
	.version-set-legend {
		padding: 0;
		font-size: 0.75rem;
		color: var(--color-text-muted);
	}
	.version-set-item {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 0.25rem 0.5rem;
		min-width: 0;
	}
</style>
