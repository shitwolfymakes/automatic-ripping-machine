<script lang="ts">
	import type { Snippet } from 'svelte';
	import { errorMessage } from '$lib/utils/errors';
	// A value in a facts grid that an admin edits in place: click it, type,
	// Enter saves (Escape cancels, leaving the field saves too). The owner
	// does the save and the reload; this only holds the draft. An owner that
	// needs help text or buttons under the input gives a `footer`; the field
	// then saves through it (and Enter), not when it loses focus.
	export interface InlineFieldActions {
		busy: boolean;
		/** Save the draft; a draft equal to the value only closes the editor. */
		save: () => void;
		cancel: () => void;
		/** Save this text instead of the draft (a footer's "use the default" button). */
		submit: (raw: string) => Promise<void>;
	}
	interface Props {
		label: string;
		value: string | null | undefined;
		type?: 'text' | 'number';
		canEdit?: boolean;
		class?: string;
		onsave: (raw: string) => Promise<void> | void;
		footer?: Snippet<[InlineFieldActions]>;
	}
	let { label, value, type = 'text', canEdit = false, class: className = '', onsave, footer }: Props = $props();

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
	async function submit(text: string) {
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
	async function save() {
		if (!editing || busy) return;
		// A number input binds a number; the owner always gets the typed text.
		const text = draft == null ? '' : String(draft);
		if (text === (value == null ? '' : String(value))) {
			editing = false;
			return;
		}
		await submit(text);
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

{#snippet editor()}
	<input
		bind:this={input}
		bind:value={draft}
		{type}
		aria-label={label}
		class="field-control inline-field-input {className}"
		disabled={busy}
		placeholder="-"
		{onkeydown}
		onblur={footer ? undefined : save}
	/>
{/snippet}

{#if editing && footer}
	<div class="inline-field-editor">
		{@render editor()}
		{@render footer({ busy, save, cancel, submit })}
		{#if error}<span class="field-error inline-field-error">{error}</span>{/if}
	</div>
{:else if editing}
	{@render editor()}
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
	/* A footer stacks help and buttons under the input, in normal flow even in a truncating cell. */
	.inline-field-editor {
		display: flex;
		flex-direction: column;
		gap: 0.375rem;
		white-space: normal;
	}
</style>
