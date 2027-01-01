<script lang="ts">
	interface Props {
		/** The radio group's accessible name. */
		label: string;
		options: { value: string; text: string }[];
		value: string;
		disabled?: boolean;
		/** A short visible caption inside the frame, before the options; omit it where a row label names the switch. */
		caption?: string;
		/** Called with the picked option; never for the current one. */
		onchange: (value: string) => void;
		/** sm: the small control height (default). md: the full control height, beside full-size buttons. */
		size?: 'sm' | 'md';
	}
	let { label, options, value, disabled = false, caption, onchange, size = 'sm' }: Props = $props();

	function choose(next: string) {
		if (next !== value) onchange(next);
	}
</script>

<div class="segmented-switch" role="radiogroup" aria-label={label} data-size={size}>
	{#if caption}
		<span class="segmented-switch-caption" aria-hidden="true">{caption}</span>
	{/if}
	{#each options as opt (opt.value)}
		<button
			type="button"
			role="radio"
			class="segmented-switch-option"
			aria-checked={value === opt.value}
			{disabled}
			onclick={() => choose(opt.value)}>{opt.text}</button
		>
	{/each}
</div>

<style>
	/* One contained segmented control at the small control height: no
	   block covers this shape (tabs-pills renders loose pills with no shared
	   frame). A caption sits inside the frame so label and options read as
	   one control. */
	.segmented-switch {
		display: inline-flex;
		/* Options drop to a second line rather than out of a narrow container. */
		flex-wrap: wrap;
		max-width: 100%;
		align-items: stretch;
		min-height: var(--control-h-sm);
		border: 1px solid var(--color-border);
		border-radius: var(--radius-md);
		overflow: hidden;
		background: var(--color-surface);
	}
	.segmented-switch-caption {
		display: inline-flex;
		align-items: center;
		padding: 0 0.5rem;
		border-right: 1px solid var(--color-border);
		font-size: 0.625rem;
		letter-spacing: 0.12em;
		text-transform: uppercase;
		color: var(--color-text-muted);
	}
	.segmented-switch-option {
		padding: 0 0.625rem;
		font-size: 0.8125rem;
		font-weight: 500;
		color: var(--color-text-muted);
		cursor: pointer;
		transition:
			background-color var(--motion-fast) var(--ease),
			color var(--motion-fast) var(--ease);
	}
	.segmented-switch-option + .segmented-switch-option {
		border-left: 1px solid var(--color-border);
	}
	.segmented-switch-option:hover:not(:disabled) {
		color: var(--color-text);
	}
	.segmented-switch-option[aria-checked='true'] {
		background: var(--color-primary);
		color: var(--color-on-primary);
	}
	.segmented-switch-option:disabled {
		cursor: default;
	}
	.segmented-switch[data-size='md'] {
		min-height: var(--control-h);
	}
	.segmented-switch[data-size='md'] .segmented-switch-option {
		padding: 0 0.875rem;
		font-size: 0.875rem;
	}
</style>
