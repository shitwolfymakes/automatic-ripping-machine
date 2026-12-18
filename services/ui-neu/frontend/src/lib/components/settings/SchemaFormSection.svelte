<script lang="ts">
	// One section card of a schema config form: its heading and blurb,
	// the body of a custom section where it has one, then its columns,
	// fields, note and advanced fields. The form draws each field's row.
	// `off`: the section's `onlyWhen` flag is false in the form's config, so
	// every field renders disabled and the section's off note says why.
	import type { Snippet } from 'svelte';
	import type { ConfigFieldMeta } from '$lib/types/api.gen';
	import type { SectionFieldGroups } from '$lib/settings/sections';

	interface Props {
		/** The section, with its fields split into their layout buckets. */
		section: SectionFieldGroups;
		/** Draws one field's row, given the id of the note that describes it (and of the heading that names it, when a layout has one) and whether it is disabled. */
		fieldRow: Snippet<[ConfigFieldMeta, string | undefined, string?, boolean?]>;
		/** Draws the body of a custom section (`section.custom`). */
		custom?: Snippet;
		/** The section's `onlyWhen` flag is false: its fields are disabled. */
		off?: boolean;
		/** Whether a field is shown now (its section's `showWhen`); every field when absent. */
		shows?: (key: string) => boolean;
	}
	let { section, fieldRow, custom, off = false, shows = () => true }: Props = $props();

	/** Id of the section's note; set only when the section hides its fields' own help. */
	const noteId = $derived(
		section.note && section.hideFieldHelp
			? `section-note-${section.title.toLowerCase().replace(/\W+/g, '-')}`
			: undefined
	);
</script>

<div data-testid="settings-section" class="panel schema-form-section">
	<h3 class="section-title schema-form-section-title">{section.title}</h3>
	{#if section.blurb}
		<p class="schema-form-section-description schema-form-section-blurb">{section.blurb}</p>
	{:else}
		<div class="schema-form-section-blurb"></div>
	{/if}
	{@render custom?.()}
	{#if section.columns.length > 0}
		<div class="schema-form-section-columns" data-testid="settings-section-columns">
			{#each section.columns as columnFields, i (i)}
				<div class="stack">
					{#each columnFields.filter((f) => shows(f.key)) as field (field.key)}
						{@render fieldRow(field, noteId, undefined, off)}
					{/each}
				</div>
			{/each}
		</div>
	{/if}
	<div class="stack">
		{#each section.fields.filter((f) => shows(f.key)) as field (field.key)}
			{@render fieldRow(field, noteId, undefined, off)}
		{/each}
	</div>
	{#if section.note}
		<p class="schema-form-section-description" id={noteId}>{section.note}</p>
	{/if}
	{#if off && section.onlyWhen}
		<p class="schema-form-section-description" data-testid="settings-section-off-note">{section.onlyWhen.offNote}</p>
	{/if}
	{#if section.advanced.length > 0}
		<hr class="schema-form-section-advanced-divider" />
		<span class="label-caps schema-form-section-advanced-label">Advanced</span>
		<div class="stack">
			{#each section.advanced.filter((f) => shows(f.key)) as field (field.key)}
				{@render fieldRow(field, noteId, undefined, off)}
			{/each}
		</div>
	{/if}
</div>

<style>
	/* the settings-section panel is p-6 (1.5rem), not .panel's
	   own p-4 (1rem) default. */
	.schema-form-section {
		padding: 1.5rem;
	}
	/* the group/section blurbs are text-sm (0.875rem/1.25rem), not panel-hint's 0.75rem - panel-hint
	   is sized for a note under a form control, a visibly smaller role. */
	.schema-form-section-description {
		font-size: 0.875rem;
		line-height: 1.25rem;
		color: var(--color-text-muted);
	}
	.schema-form-section-title {
		margin-bottom: 0.25rem;
	}
	.schema-form-section-blurb {
		margin-bottom: 1rem;
	}
	/* columns: side by side on desktop, stacked on mobile - the fit-width
	   minimum (18rem) is what collapses the grid to one column on a narrow
	   panel without a media query. */
	.schema-form-section-columns {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(min(18rem, 100%), 1fr));
		gap: 1.5rem;
		margin-bottom: 1rem;
	}
	.schema-form-section-advanced-divider {
		margin: 0.5rem 0 1rem;
		border: none;
		border-top: 1px solid var(--color-border);
	}
	.schema-form-section-advanced-label {
		display: block;
		margin-bottom: 0.5rem;
	}
</style>
