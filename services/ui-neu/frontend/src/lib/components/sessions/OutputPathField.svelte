<script lang="ts">
	import type { MediaType, TemplatePreviewRequest } from '$lib/types/api.gen';
	import { mediaTokens, type TemplateScope } from '../../sessions/sample-tokens';
	import { TemplatePreview } from '../../stores/session-template-preview.svelte';

	interface Props {
		value: string;
		mediaType: MediaType;
		onchange: (v: string) => void;
		has_transcode_preset?: boolean;
		/** `extra` is one entry of a movie or TV session's extras templates, which also has {extra_title}. */
		scope?: TemplateScope;
		id?: string;
		disabled?: boolean;
		/** Id of the message that marks the input invalid; unset while it is valid. */
		errorId?: string;
	}

	let {
		value,
		mediaType,
		onchange,
		has_transcode_preset,
		scope = 'main',
		id,
		disabled = false,
		errorId
	}: Props = $props();

	// Tokens that commonly have no value; each gets an extra chip inserting {token?}. The edition tokens are
	// empty for the one kept version of a film, so their required form fails the apply for most movies.
	const OPTIONAL_CHIPS = new Set(['year', 'edition', 'plex_edition']);

	const preview = new TemplatePreview();

	function previewRequest(
		template: string,
		type: MediaType,
		hasPreset: boolean | undefined,
		scope: TemplateScope
	): TemplatePreviewRequest {
		const body: TemplatePreviewRequest = { template, media_type: type };
		if (scope !== 'main') {
			body.scope = scope;
		}
		if (hasPreset !== undefined) {
			body.has_transcode_preset = hasPreset;
		}
		return body;
	}

	$effect(() => {
		// Read every value the preview depends on here, so a change to any of
		// them previews again.
		const template = value;
		const type = mediaType;
		const hasPreset = has_transcode_preset;
		const templateScope = scope;

		preview.cancel();

		if (!template) {
			preview.clear();
			return;
		}

		preview.schedule(() => previewRequest(template, type, hasPreset, templateScope));

		return preview.cancel;
	});

	function insertToken(token: string, optional = false) {
		const newValue = value + `{${token}${optional ? '?' : ''}}`;
		onchange(newValue);
	}

	let tokens = $derived(mediaTokens(mediaType, scope));
</script>

<div class="stack stack-sm">
	<!-- Text input -->
	<input
		type="text"
		{id}
		class="mono field-control output-path-field-input"
		{value}
		oninput={(e) => onchange((e.target as HTMLInputElement).value)}
		{disabled}
		aria-invalid={errorId ? 'true' : undefined}
		aria-describedby={errorId}
	/>

	<!-- Token chips (hidden when read-only — nothing to insert) -->
	{#if !disabled}
		<div class="cluster output-path-field-tokens">
			{#each tokens as token (token)}
				<button type="button" onclick={() => insertToken(token)} class="chip mono output-path-field-token">
					{`{${token}}`}
				</button>
				{#if OPTIONAL_CHIPS.has(token)}
					<button
						type="button"
						onclick={() => insertToken(token, true)}
						class="chip mono output-path-field-token"
						title={`Optional: dropped with its brackets when the job has no ${token}`}
					>
						{`{${token}?}`}
					</button>
				{/if}
			{/each}
		</div>
		{#if tokens.includes('year')}
			<p class="output-path-field-hint">
				Add ? to make a token optional, for example {'{year?}'}. It is dropped with its brackets when the job has no
				value.
			</p>
		{/if}
	{/if}

	<!-- Live preview -->
	{#if preview.expansion !== null}
		<div class="output-path-field-preview">
			<span class="output-path-field-preview-label">LIVE PREVIEW</span>
			<span class="mono output-path-field-preview-value">{preview.expansion}</span>
		</div>
	{/if}
	{#if preview.expansion !== null && preview.expansionWithoutOptional !== null}
		<div class="output-path-field-preview">
			<span class="output-path-field-preview-label">WITH OPTIONAL VALUES EMPTY</span>
			<span class="mono output-path-field-preview-value">{preview.expansionWithoutOptional}</span>
		</div>
	{/if}
	{#if preview.error !== null}
		<div class="output-path-field-preview output-path-field-preview-error">
			<span class="output-path-field-preview-label output-path-field-error-label">PREVIEW ERROR</span>
			<span class="mono output-path-field-preview-value output-path-field-error-value">{preview.error}</span>
		</div>
	{/if}
</div>

<style>
	/* the text is font-mono 0.875rem/1.25rem - .field-control's own
	   font-size/line-height (also 0.875rem/1.25rem) already match, so .mono
	   only needs to add the family; nothing to restate here. */
	.output-path-field-input {
		width: 100%;
	}
	.output-path-field-hint {
		margin: 0;
		font-size: 0.75rem;
		line-height: 1rem;
		color: var(--color-text-secondary);
	}
	.output-path-field-tokens {
		gap: 0.375rem;
	}
	/* chips are rounded bg-primary/10 px-2 py-0.5 font-mono text-xs font-medium text-primary with
	   hover:bg-primary/20 - chip's own radius
	   (--radius-sm, matches rounded's default) and background/hover tokens
	   already match; only the font (mono, not chip's default sans) and
	   weight need restating. */
	.output-path-field-token {
		line-height: 1rem;
		font-weight: 500;
	}
	/* a plain neutral surface (rounded-md, px-3 py-2) with no equivalent block; --color-primary-tint-1
	   is the nearest role (panel-section's own background) since no neutral surface token exists. */
	.output-path-field-preview {
		border-radius: var(--radius-md);
		background: var(--color-primary-tint-1);
		padding: 0.5rem 0.75rem;
	}
	/* the error variant used bg-red-50/dark:bg-red-900/20 instead of the
	   neutral gray - the danger-soft token pair reproduces that. */
	.output-path-field-preview-error {
		background: var(--color-danger-soft);
	}
	/* labels are text-xs font-semibold uppercase tracking-wide (12px/16px, tracking 0.025em) - NOT
	   .eyebrow's metrics (10.5px, tracking 0.12em),
	   so restated in full here rather than borrowed from a block that looks
	   similar but measures differently. */
	.output-path-field-preview-label {
		margin-right: 0.5rem;
		font-size: 0.75rem;
		line-height: 1rem;
		font-weight: 600;
		letter-spacing: 0.025em;
		text-transform: uppercase;
		color: var(--color-text-faint);
	}
	/* the error label was red-500 in both modes; --color-danger-text is red-600/red-400 across
	   modes, an accepted mode-dependent shift. */
	.output-path-field-error-label {
		color: var(--color-danger-text);
	}
	/* preview/error value text: font-mono text-sm (0.875rem/1.25rem), break-all (not overflow-wrap's
	   word-preferring break-word), so long output-path strings break at any character rather than
	   only at word boundaries. */
	.output-path-field-preview-value {
		word-break: break-all;
		font-size: 0.875rem;
		line-height: 1.25rem;
		color: var(--color-text-secondary);
	}
	.output-path-field-error-value {
		color: var(--color-danger-text);
	}
</style>
