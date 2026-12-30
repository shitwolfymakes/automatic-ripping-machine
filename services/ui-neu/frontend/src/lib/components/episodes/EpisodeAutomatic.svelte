<script lang="ts">
	// The episode screen's Automatic and Output lines: the settings that placed
	// the episodes on their own, and the session and folder the tracks are
	// named into. Each phrase wraps whole; the folder breaks only at "/".
	import type { OutputNames } from '../../episodes/output-names';
	import { pathSegments } from '$lib/utils/path';

	interface Props {
		/** The Automatic phrases; empty while the settings are unknown. */
		phrases: string[];
		/** The session's output names; null when no session is routed. */
		output: OutputNames | null;
	}
	let { phrases, output }: Props = $props();
</script>

<dl class="episode-automatic">
	{#if phrases.length > 0}
		<dt>Automatic</dt>
		<dd class="episode-automatic-items">
			{#each phrases as phrase (phrase)}<span class="episode-automatic-item">{phrase}</span>{/each}
			<a class="episode-automatic-item" href="/settings#Identification/episode_sources">Settings</a>
		</dd>
	{/if}
	<dt>Output</dt>
	<dd class="episode-automatic-items">
		{#if output}
			{#if output.session}<span class="episode-automatic-item">{output.session}</span>{/if}
			{#if output.folder}
				<span class="episode-automatic-path"
					>{#each pathSegments(output.folder) as segment, i (i)}<span class="episode-automatic-item">{segment}</span
						><wbr />{/each}</span
				>
			{/if}
		{:else}
			<span class="episode-automatic-item">No session routed yet</span>
		{/if}
	</dd>
</dl>

<style>
	.episode-automatic {
		display: grid;
		grid-template-columns: max-content minmax(0, 1fr);
		gap: 0.25rem 0.75rem;
		font-size: 0.75rem;
		color: var(--color-text-muted);
	}
	.episode-automatic-items {
		display: flex;
		flex-wrap: wrap;
		gap: 0.125rem 1rem;
		min-width: 0;
		color: var(--color-text-secondary);
	}
	.episode-automatic-item {
		white-space: nowrap;
	}
	.episode-automatic-path {
		min-width: 0;
		font-family: var(--font-mono);
	}
</style>
