<script lang="ts">
	// The held match's banner: ARM found a match (Use this title, Search
	// instead), or a shortlist of close titles with its table and Search.
	import Alert from '$lib/components/shared/Alert.svelte';
	import ReviewBanner from '$lib/components/shared/ReviewBanner.svelte';
	import type { JobView, ResolveResponse } from '$lib/types/api.gen';
	import { acceptIdentitySuggestion } from '$lib/api/jobs';
	import { saveErrorMessage } from '$lib/api/client';
	import { heldReportOf, isShortlist } from '$lib/jobs/review';
	import { discRuntime, shortlistRows } from '$lib/jobs/match-explain';
	import { suggestionBanner } from '$lib/jobs/review-card';
	import { providerLabel } from '$lib/settings/provider-labels';
	import MatchWhy from './MatchWhy.svelte';

	interface Props {
		job: JobView;
		canAct: boolean;
		onaccepted?: (resp: ResolveResponse) => void;
		/** Hands off to a manual search; without it the banner offers none (the job page has its search panel). */
		onsearch?: () => void;
	}

	let { job, canAct, onaccepted, onsearch }: Props = $props();

	// The match identify held for the operator (auto-apply off, or an
	// ambiguous CD layout). Accept applies it; Search, when offered, hands off to the manual search.
	let report = $derived(heldReportOf(job));
	// A CD matched by track layout where several releases fit: the backend
	// ranked them, so this is the closest, but not the only, candidate.
	let tocCandidateCount = $derived(report?.toc_candidates?.length ?? 0);
	// Several close titles fit: the operator picks a row instead of confirming one match.
	let rows = $derived(report && isShortlist(report) ? shortlistRows(report) : []);
	let discMinutes = $derived(discRuntime(report));
	// "Iron Man (2008), from TMDb": the match under the headline.
	let matchLine = $derived.by(() => {
		const held = report?.held;
		if (!held) return '';
		const title = held.year == null ? held.title : `${held.title} (${held.year})`;
		return held.provider ? `${title}, from ${providerLabel(held.provider)}` : title;
	});
	let accepting = $state(false);
	// The report this banner accepted: its button stays disabled until the
	// parent's refresh drops the banner (a second accept would only get a 409).
	let acceptedReport = $state.raw<typeof report>(null);
	let errorMessage = $state<string | null>(null);
	let busy = $derived(accepting || (acceptedReport !== null && acceptedReport === report));

	async function accept(alternative?: number) {
		accepting = true;
		errorMessage = null;
		try {
			const accepted = report;
			const resp =
				alternative === undefined
					? await acceptIdentitySuggestion(job.id)
					: await acceptIdentitySuggestion(job.id, alternative);
			acceptedReport = accepted;
			onaccepted?.(resp);
		} catch (e) {
			errorMessage = saveErrorMessage(e);
		} finally {
			accepting = false;
		}
	}
</script>

{#snippet failure()}
	{#if errorMessage}
		<Alert tone="danger" class="mt-2">{errorMessage}</Alert>
	{/if}
{/snippet}

{#if report}
	<ReviewBanner
		spec={suggestionBanner(rows.length > 0)}
		{busy}
		onusematch={canAct ? () => accept() : undefined}
		onsearch={canAct && onsearch ? onsearch : undefined}
	>
		{#if rows.length > 0}
			<div data-testid="identity-shortlist">
				<p>Pick the right one{discMinutes != null ? `; the disc runs ${Math.round(discMinutes)} min` : ''}.</p>
				<table class="table table-compact mt-2">
					<thead>
						<tr>
							<th class="table-header">Title</th>
							<th class="table-header">Kind</th>
							<th class="table-header table-right">Runtime</th>
							<th class="table-header table-right">Score</th>
							{#if canAct}<th class="table-header"><span class="sr-only">Use</span></th>{/if}
						</tr>
					</thead>
					<tbody>
						{#each rows as row (row.index)}
							<tr class="table-row" data-testid="shortlist-row">
								<td class="table-cell">
									{row.title}
									{#if row.note}<span class="identity-suggestion-note">, {row.note}</span>{/if}
								</td>
								<td class="table-cell">{row.kind}</td>
								<td class="table-cell table-right">{row.runtime}</td>
								<td class="table-cell table-right">{row.score}</td>
								{#if canAct}
									<td class="table-cell table-right">
										<button
											type="button"
											class="btn btn-primary btn-sm"
											disabled={busy}
											onclick={() => accept(row.index)}>Use this</button
										>
									</td>
								{/if}
							</tr>
						{/each}
					</tbody>
				</table>
				{@render failure()}
			</div>
		{:else}
			<div data-testid="identity-suggestion">
				<p class="identity-suggestion-match">{matchLine}</p>
				{#if tocCandidateCount > 1}
					<!-- Template literal on purpose: Svelte 5 compiles a bare {n} to ${n ?? ''}, an arm a number can never cover; the literal keeps branch coverage at 100%. -->
					<p>
						{`One of ${tocCandidateCount} releases that fit this disc's track layout. Use ${onsearch ? 'Search instead' : 'the Title tab'} to pick another.`}
					</p>
				{/if}
				<MatchWhy {report} />
				{@render failure()}
			</div>
		{/if}
	</ReviewBanner>
{/if}

<style>
	/* The match line is the one fact the operator confirms: body text in the banner's detail. */
	.identity-suggestion-match {
		color: var(--color-text);
	}
	.identity-suggestion-note {
		color: var(--color-text-muted);
	}
</style>
