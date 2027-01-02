<script lang="ts" generics="K extends string">
	// One radio group of segment buttons in the log terminal's toolbar, under a visible label.
	interface Props {
		/** The group's visible label (Source, Level); it also names the group. */
		label: string;
		/** The segments, in order. */
		options: { key: K; label: string }[];
		/** The chosen segment's key. */
		value: K;
		/** Each button's data-testid is `<testid>-<key>`. */
		testid: string;
		/** A segment was clicked. */
		onpick: (key: K) => void;
	}

	let { label, options, value, testid, onpick }: Props = $props();
	const labelId = $props.id();
</script>

<div class="log-view-segment-group" role="radiogroup" aria-labelledby={labelId}>
	<span class="log-view-segment-label" id={labelId}>{label}</span>
	{#each options as f (f.key)}
		<button
			type="button"
			role="radio"
			aria-checked={value === f.key}
			data-testid="{testid}-{f.key}"
			onclick={() => {
				onpick(f.key);
			}}
			class="log-view-segment">{f.label}</button
		>
	{/each}
</div>

<style>
	.log-view-segment-group {
		display: flex;
		align-items: center;
		gap: 2px;
	}
	.log-view-segment-label {
		margin-inline-end: 0.25rem;
		font-size: 0.6875rem;
		font-weight: 600;
		letter-spacing: 0.02em;
		color: var(--color-terminal-dim);
	}
	.log-view-segment {
		border-radius: var(--radius-sm);
		padding: 0.25rem 0.5625rem;
		font-size: 0.75rem;
		line-height: 1rem;
		font-weight: 500;
		color: var(--color-terminal-dim);
		background: transparent;
		transition:
			background-color var(--motion-fast) var(--ease),
			color var(--motion-fast) var(--ease);
	}
	.log-view-segment:hover {
		background: color-mix(in srgb, var(--color-terminal-ink) 6%, transparent);
	}
	.log-view-segment[aria-checked='true'] {
		background: var(--color-terminal-selected);
		color: var(--color-on-terminal-selected);
	}
</style>
