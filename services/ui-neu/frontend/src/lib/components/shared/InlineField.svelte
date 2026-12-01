<script lang="ts">
	import { errorMessage } from '$lib/utils/errors';
	// A value in a facts grid that an admin edits in place: click it, type,
	// Enter saves (Escape cancels, leaving the field saves too). The owner
	// does the save and the reload; this only holds the draft.
	interface Props {
		label: string;
		value: string | null | undefined;
		type?: 'text' | 'number';
		min?: number;
		canEdit?: boolean;
		class?: string;
		onsave: (raw: string) => Promise<void> | void;
	}
	let { label, value, type = 'text', min, canEdit = false, class: className = '', onsave }: Props = $props();

	let editing = $state(false);
	let draft = $state<string | number>('');
	let busy = $state(false);
	let error = $state<string | null>(null);
	let input = $state<HTMLInputElement | undefined>(undefined);

	const shown = $derived(value == null || value === '' ? '-' : String(value));

	// Only the button calls this, and it is shown only while editable and not
	// editing (a save in flight keeps the editor open).
	function open() {
		draft = value == null ? '' : String(value);
		error = null;
		editing = true;
	}
	$effect(() => {
		if (editing) input?.focus();
	});
	async function save() {
		if (!editing || busy) return;
		// A number input binds a number; the owner always gets the typed text.
		const text = draft == null ? '' : String(draft);
		if (text === (value == null ? '' : String(value))) {
			editing = false;
			return;
		}
		busy = true;
		error = null;
		try {
			await onsave(text);
			editing = false;
		} catch (e) {
			error = errorMessage(e, 'Save failed');
		} finally {
			busy = false;
		}
	}
	function cancel() {
		editing = false;
		error = null;
	}
	function onkeydown(e: KeyboardEvent) {
		if (e.key === 'Enter') {
			e.preventDefault();
			save();
		} else if (e.key === 'Escape') {
			e.preventDefault();
			cancel();
		}
	}
</script>

{#if editing}
	<input
		bind:this={input}
		bind:value={draft}
		{type}
		{min}
		aria-label={label}
		class="field-control inline-field-input {className}"
		disabled={busy}
		placeholder="-"
		{onkeydown}
		onblur={save}
	/>
	{#if error}<span class="field-error inline-field-error">{error}</span>{/if}
{:else if canEdit}
	<button type="button" class="inline-field-value {className}" aria-label="Edit {label}" title="Edit" onclick={open}
		>{shown}</button
	>
{:else}
	<span class={className}>{shown}</span>
{/if}

<style>
	/* The value box and its editor both fill their container, so they are the
	   same size and opening the editor doesn't shift the layout. */
	.inline-field-value {
		display: block;
		width: 100%;
		padding: 0 0.25rem 1px;
		/* A faint dashed box marks the value as editable even at rest. */
		border: 1px dashed var(--color-border);
		border-radius: var(--radius-sm);
		background: none;
		font: inherit;
		color: inherit;
		text-align: left;
		cursor: text;
	}
	.inline-field-value:hover,
	.inline-field-value:focus-visible {
		border-color: var(--color-primary);
		background: var(--color-primary-tint-2);
		outline: none;
	}
	.inline-field-input {
		width: 100%;
		min-height: 0;
		padding: 0 0.25rem 1px;
		border-radius: var(--radius-sm);
		font: inherit;
		line-height: inherit;
	}
	.inline-field-error {
		display: block;
		margin-top: 0.25rem;
	}
</style>
