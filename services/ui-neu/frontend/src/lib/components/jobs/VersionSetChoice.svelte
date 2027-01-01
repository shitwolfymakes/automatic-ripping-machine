<script lang="ts">
	import type { JobView, TrackView } from '$lib/types/api.gen';
	import { patchJob } from '$lib/api/jobs';
	import EditionField from '$lib/components/jobs/EditionField.svelte';
	import { errorMessage } from '$lib/utils/errors';
	import { formatTrackDuration } from '$lib/utils/format';
	import { tickMeaning } from '$lib/jobs/rip-plan';
	import { UNRIPPABLE_LABEL } from '$lib/jobs/title-class';
	import {
		allVersionsLine,
		allVersionsSize,
		angleChoices,
		choiceEdits,
		choiceMode,
		foldedChoice,
		mainOnly,
		memberNumbers,
		otherMembers,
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

	let mode = $derived(choiceMode(set, multiOn));
	let keptIds = $derived(saved?.set === set ? saved.ids : mode.ticked.map(idOf));
	let current = $derived<VersionMember | null>(mode.ticked[0] ?? null);
	let anchor = $derived(current ?? set.members[0]);
	let views = $derived(viewChoices(set, anchor));
	let angles = $derived(angleChoices(set, anchor));
	let others = $derived(otherMembers(set));
	let hasAxes = $derived(views.length > 1 || angles.length > 1);
	let has3d = $derived(set.members.some((m) => m.view === '3d'));
	let onGrid = $derived(current !== null && !mode.allTicked && !others.includes(current));
	let allSize = $derived(allVersionsSize(set, tracks));
	// All versions cannot keep a version that cannot be ticked.
	let allLocked = $derived(set.members.some(locked));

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
		save(on ? set.members.map(idOf) : mainOnly(set));
	}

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
	// A typed edition reaches the file names with one version kept or several: the backend keeps it in every
	// name of the set (`version_naming`).
	const EDITION_HELP = 'Names this version in the rows and in output file names.';
	const ALL_LOCKED_TITLE = 'One of the versions cannot be ticked, so they cannot all be kept.';
</script>

{#snippet facts(member: VersionMember)}
	<span class="version-set-facts">
		{formatTrackDuration(member.row.durationSeconds)} | {member.row.sizeLabel}
	</span>
{/snippet}

{#snippet detail(member: VersionMember)}
	<span class="version-set-detail">
		{#if member.row.unrippable}
			<span class="chip chip-sm chip-warning">{UNRIPPABLE_LABEL}</span>
		{:else}
			<span class="version-set-line">{versionLine(set, member)}</span>
		{/if}
		<span class="version-set-source mono">{member.row.sourceRef}</span>
		{#if member.row.classLabel}
			<span class="chip chip-sm">{member.row.classLabel.text}</span>
		{/if}
	</span>
{/snippet}

{#snippet chips(member: VersionMember)}
	{#each versionChips(set, member) as chip (chip)}
		<span class="chip chip-sm chip-info">{chip}</span>
	{/each}
{/snippet}

{#snippet fullRow(member: VersionMember, kind: 'radio' | 'checkbox')}
	<label class="version-set-item" data-testid="version-member">
		{#if kind === 'radio'}
			<input
				type="radio"
				name="{groupName}-pick"
				aria-label={label(member)}
				checked={!mode.allTicked && current === member}
				disabled={locked(member)}
				onchange={() => choose(member)}
			/>
		{:else}
			<input
				type="checkbox"
				aria-label={label(member)}
				checked={!member.row.excluded}
				disabled={locked(member)}
				onchange={(e) => toggleMember(member, e.currentTarget.checked)}
			/>
		{/if}
		<span class="mono">#{member.row.index}</span>
		{@render chips(member)}
		{@render facts(member)}
		{@render detail(member)}
	</label>
{/snippet}

{#snippet allRow(kind: 'radio' | 'checkbox')}
	<fieldset class="version-set-group">
		<legend class="version-set-legend">All versions</legend>
		<label class="version-set-item" data-testid="version-all">
			<input
				type={kind}
				name={kind === 'radio' ? `${groupName}-pick` : undefined}
				aria-label="All versions"
				checked={mode.allTicked}
				disabled={allLocked}
				title={allLocked ? ALL_LOCKED_TITLE : undefined}
				onchange={(e) => (kind === 'radio' ? chooseAll() : toggleAll(e.currentTarget.checked))}
			/>
			<span class="chip chip-sm chip-info">{set.members.length} titles</span>
			<span class="version-set-facts">{allSize ? `${allSize} in total` : 'size unknown'}</span>
			<span class="version-set-line">{allVersionsLine(set)}</span>
			<span class="mono">{memberNumbers(set)}</span>
		</label>
	</fieldset>
{/snippet}

{#snippet edition(member: VersionMember)}
	<div class="version-set-item version-set-edition" data-testid="version-edition">
		<span class="version-set-facts">Edition name</span>
		<EditionField
			jobId={job.id}
			trackId={idOf(member)}
			edition={trackOf(member)?.edition}
			{canEdit}
			onsaved={onrefresh}
		/>
	</div>
{/snippet}

<div class="version-set" data-testid="version-set-choice">
	<div>
		<h5 class="eyebrow">Which version of the film to keep</h5>
		<p class="field-help">Keep all of them, or pick a view and an angle, or one of the other versions.</p>
	</div>
	{#key redraws}
		{@render allRow(mode.multi ? 'checkbox' : 'radio')}
		{#if mode.multi}
			{#each set.members as member (idOf(member))}
				{@render fullRow(member, 'checkbox')}
				{@render edition(member)}
			{/each}
			<p class="field-help">{EDITION_HELP}</p>
		{:else if hasAxes}
			{#if views.length > 1}
				<fieldset class="version-set-group">
					<legend class="version-set-legend">View</legend>
					{#each views as { value: view, target } (view)}
						<label class="version-set-item">
							<input
								type="radio"
								name="{groupName}-view"
								aria-label={viewText(view)}
								checked={onGrid && anchor.view === view}
								disabled={locked(target)}
								onchange={() => choose(target)}
							/>
							<span>{viewText(view)}</span>
							{@render facts(target)}{@render detail(target)}
						</label>
					{/each}
				</fieldset>
			{/if}
			{#if angles.length > 1}
				<fieldset class="version-set-group">
					<legend class="version-set-legend">Angle</legend>
					{#each angles as { value: angle, target } (idOf(target))}
						<label class="version-set-item">
							<input
								type="radio"
								name="{groupName}-angle"
								aria-label="Angle {angle}"
								checked={onGrid && anchor === target}
								disabled={locked(target)}
								onchange={() => choose(target)}
							/>
							<span>Angle {angle}</span>
							{#if target.view !== anchor.view}
								<!-- Only the other view has this angle: choosing it changes the view too. -->
								<span class="chip chip-sm chip-info">{viewText(target.view)}</span>
							{/if}
							{@render facts(target)}{@render detail(target)}
						</label>
					{/each}
				</fieldset>
			{/if}
			{#if others.length > 0}
				<fieldset class="version-set-group">
					<legend class="version-set-legend">Other versions</legend>
					{#each others as member (idOf(member))}
						{@render fullRow(member, 'radio')}
					{/each}
				</fieldset>
			{/if}
		{:else}
			{#each set.members as member (idOf(member))}
				{@render fullRow(member, 'radio')}
			{/each}
		{/if}
		{#if mode.soleKept}
			<!-- Keyed by the kept version: a name being typed for one never lands on the next one picked. -->
			{#key idOf(mode.soleKept)}
				{@render edition(mode.soleKept)}
			{/key}
			<p class="field-help">{EDITION_HELP}</p>
		{/if}

		<label class="version-set-item">
			<input
				type="checkbox"
				aria-label="Keep more than one"
				checked={mode.multi}
				disabled={!canEdit || busy}
				onchange={(e) => toggleMulti(e.currentTarget.checked)}
			/>
			<span>Keep more than one</span>
			{#if mode.multi}<span class="field-help">Tick every version to keep.</span>{/if}
		</label>
	{/key}

	{#if has3d}
		<p class="alert alert-info">3D titles keep their 3D only with a passthrough session.</p>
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
	.version-set-edition {
		margin-left: 1.5rem;
		font-size: 0.75rem;
	}
	.version-set-facts,
	.version-set-line {
		color: var(--color-text-secondary);
	}
	.version-set-detail {
		display: inline-flex;
		flex-wrap: wrap;
		gap: 0.25rem 0.5rem;
		min-width: 0;
	}
	.version-set-source {
		color: var(--color-text-muted);
	}
</style>
