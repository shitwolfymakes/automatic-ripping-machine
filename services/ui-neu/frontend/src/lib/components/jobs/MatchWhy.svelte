<script lang="ts">
	import Alert from '$lib/components/shared/Alert.svelte';
	import type { IdentifyReport } from '$lib/types/api.gen';
	import { matchExplanation } from '$lib/jobs/match-explain';
	import Glyph from '$lib/components/shared/Glyph.svelte';

	interface Props {
		report: IdentifyReport | null;
		/** The operator set the title by hand (a manual title claim): there is no match to explain. */
		setByHand?: boolean;
	}

	let { report, setByHand = false }: Props = $props();

	let why = $derived(matchExplanation(report, setByHand));
</script>

{#if why && report}
	<details class="match-why" data-testid="match-why">
		<summary>Why this match<Glyph name="chevron-right" class="h-3 w-3 chevron" /></summary>
		{#if report.text_disagrees}
			<Alert tone="warning" class="mt-2" role="note">The disc's text and runtime don't look like this title.</Alert>
		{/if}
		{#if report.auto_picked}
			<Alert tone="info" class="mt-2" role="note">
				Several titles fit closely, so ARM applied the top one. Pick another from the title search if it is wrong.
			</Alert>
		{/if}
		<ul class="match-why-parts" aria-label="Score by part">
			{#each why.parts as part (part.label)}
				<li><strong>{part.label}</strong> {part.points}, {part.detail}</li>
			{/each}
		</ul>
		<ul class="match-why-evidence" aria-label="Evidence used">
			{#each why.evidence as line (line)}
				<li>{line}</li>
			{/each}
		</ul>
	</details>
{/if}

<style>
	.match-why summary {
		display: inline-flex;
		align-items: center;
		gap: 0.25rem;
		cursor: pointer;
		color: var(--color-primary-text);
		font-weight: 600;
	}
	/* :global: the class lands on the svg element Glyph renders, a child component's markup, not an element in this template. */
	.match-why[open] summary :global(.chevron) {
		transform: rotate(90deg);
	}
	.match-why-parts,
	.match-why-evidence {
		display: grid;
		gap: 0.25rem;
		margin-top: 0.5rem;
		padding-left: 1.25rem;
		font-size: 0.8125rem;
		color: var(--color-text-muted);
	}
</style>
