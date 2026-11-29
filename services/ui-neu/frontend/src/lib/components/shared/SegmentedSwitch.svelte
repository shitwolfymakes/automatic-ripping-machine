<script lang="ts" generics="T extends string">
	// One contained segmented control at the small control height: no block
	// covers this shape (tabs-pills renders loose pills with no shared frame).
	// The caption sits inside the frame so label and options read as one control.
	interface Props {
		/** The caption inside the frame. */
		label: string;
		/** The group's accessible name. */
		name: string;
		options: { value: T; label: string }[];
		value: T;
		disabled?: boolean;
		onchoose: (value: T) => void;
	}

	let { label, name, options, value, disabled = false, onchoose }: Props = $props();
</script>

<div class="segmented-switch" role="radiogroup" aria-label={name}>
	<span class="segmented-switch-label" aria-hidden="true">{label}</span>
	{#each options as opt (opt.value)}
		<button
			type="button"
			role="radio"
			class="segmented-switch-option"
			aria-checked={value === opt.value}
			{disabled}
			onclick={() => onchoose(opt.value)}>{opt.label}</button
		>
	{/each}
</div>

<style>
	.segmented-switch {
		display: inline-flex;
		align-items: stretch;
		min-height: var(--control-h-sm);
		border: 1px solid var(--color-border);
		border-radius: var(--radius-md);
		overflow: hidden;
		background: var(--color-surface);
	}
	.segmented-switch-label {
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
</style>
