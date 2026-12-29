<script lang="ts">
	import FieldLabel from '$lib/components/shared/FieldLabel.svelte';
	import type { DocsLink } from '$lib/docs/field-docs';

	// One of the Identity card's checkbox options, labelled, with the docs link
	// for its setting, and described by the help text the card draws for it.
	let {
		label,
		docsId,
		docsLink,
		describedby,
		checked,
		disabled,
		onchange
	}: {
		label: string;
		// Registry id of the setting the box writes (config.<key>).
		docsId: string;
		// A link resolved by the caller, in place of the registry entry for `docsId`.
		docsLink?: DocsLink | null;
		describedby: string;
		checked: boolean;
		disabled: boolean;
		onchange: (checked: boolean) => void;
	} = $props();

	const id = $props.id();
</script>

<div class="field field-row">
	<input
		{id}
		type="checkbox"
		aria-label={label}
		aria-describedby={describedby}
		{checked}
		{disabled}
		onchange={(e) => onchange((e.currentTarget as HTMLInputElement).checked)}
	/>
	<FieldLabel for={id} {label} {docsId} {docsLink} />
</div>
