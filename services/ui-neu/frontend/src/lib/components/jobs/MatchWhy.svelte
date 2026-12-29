<script lang="ts">
	import type { IdentifyReport } from '$lib/types/api.gen';
	import { matchExplanation } from '$lib/jobs/match-explain';

	interface Props {
		report: IdentifyReport | null;
		/** The operator set the title by hand (a manual title claim). */
		setByHand?: boolean;
	}

	let { report, setByHand = false }: Props = $props();

	let why = $derived(matchExplanation(report, setByHand));
</script>

{#if why && report}
	<details class="match-why" data-testid="match-why">
		<summary>Why this match</summary>
		{#if report.text_disagrees}
			<p class="alert alert-warning mt-2" role="note">The disc's text and runtime don't look like this title.</p>
		{/if}
		{#if report.auto_picked}
			<p class="alert alert-info mt-2" role="note">
				Several titles fit closely, so ARM applied the top one. Pick another from the title search if it is wrong.
			</p>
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
{:else if setByHand && report}
	<p class="alert alert-info mt-2" role="note" data-testid="match-why-manual">
		You set this title yourself; ARM's own match is not applied.
	</p>
{/if}

<style>
	.match-why summary {
		cursor: pointer;
		color: var(--color-primary-text);
		font-weight: 600;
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
