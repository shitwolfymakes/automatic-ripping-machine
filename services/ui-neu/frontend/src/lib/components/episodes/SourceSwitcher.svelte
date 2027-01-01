<script lang="ts">
	// The episode sources, one button each with its rank and result: clicking
	// one previews it. With a preview on screen, the bar under the options says
	// what applying it changes, with Discard and Pin and apply. Presentational -
	// the panel owns the requests. Read-only when not `interactive` (a guest).
	import type { Snippet } from 'svelte';
	import { pinSentence, previewBarText, type SwitcherSource } from '../../episodes/switcher';

	interface Props {
		sources: SwitcherSource[];
		interactive: boolean;
		busy: boolean;
		onpick: (source: SwitcherSource) => void;
		/** The preview on screen: its changed and hand-set track counts, its source's label and the label of the
		 * source applied now; null when none is shown. */
		bar: { changed: number; kept: number; label: string; current: string | null } | null;
		ondiscard: () => void;
		onapply: () => void;
		/** The previewed source's options, when it has any. */
		options?: Snippet;
		children?: Snippet;
	}
	let { sources, interactive, busy, onpick, bar, ondiscard, onapply, options, children }: Props = $props();
</script>

<div class="panel panel-compact source-switcher">
	<div class="source-switcher-head">
		<span class="eyebrow">{interactive ? 'Sources, pick one to preview it' : 'Sources'}</span>
		{#if interactive}
			<a class="source-switcher-setup" href="/settings#Identification/episode_sources">Set up sources</a>
		{/if}
	</div>
	<div class="source-switcher-list" role="group" aria-label="Episode sources">
		{#each sources as s (s.provider)}
			<button
				type="button"
				class="btn btn-sm source-switcher-source"
				aria-pressed={s.state === 'previewing'}
				disabled={!interactive || !s.previewable || busy}
				onclick={() => onpick(s)}
			>
				<strong>{s.label}</strong>
				<span class="source-switcher-result">{s.text}</span>
			</button>
		{/each}
	</div>

	{@render options?.()}

	{#if bar}
		<div class="source-switcher-bar" role="status">
			<div class="source-switcher-bar-text">
				<p>{previewBarText(bar.changed, bar.kept, bar.label)}</p>
				<p class="source-switcher-pin">{pinSentence(bar.label, bar.current)}</p>
			</div>
			<div class="source-switcher-bar-actions">
				<button type="button" class="btn btn-ghost btn-sm" disabled={busy} onclick={ondiscard}>Discard</button>
				<button type="button" class="btn btn-primary btn-sm" disabled={busy} onclick={onapply}
					>Pin and apply {bar.label}</button
				>
			</div>
		</div>
	{/if}

	{@render children?.()}
</div>

<style>
	.source-switcher {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
	}
	.source-switcher-head {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 0.5rem 1rem;
	}
	.source-switcher-setup {
		margin-left: auto;
		font-size: 0.8125rem;
	}
	.source-switcher-list {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem;
	}
	.source-switcher-source {
		flex-direction: column;
		align-items: flex-start;
		gap: 0;
		text-align: left;
	}
	.source-switcher-result {
		font-size: 0.75rem;
		font-weight: 400;
		color: var(--color-text-secondary);
	}
	.source-switcher-bar {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem 1rem;
		padding: 0.5rem 0.75rem;
		border-radius: var(--radius-md);
		background: var(--color-warning-soft);
		color: var(--color-on-warning-soft);
	}
	.source-switcher-bar-text {
		display: flex;
		flex-direction: column;
		gap: 0.125rem;
		font-size: 0.875rem;
	}
	.source-switcher-pin {
		font-size: 0.75rem;
	}
	.source-switcher-bar-actions {
		display: flex;
		gap: 0.5rem;
		margin-left: auto;
	}
</style>
