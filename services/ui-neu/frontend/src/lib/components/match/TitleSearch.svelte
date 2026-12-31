<script lang="ts">
	import type { JobView, ProviderRecordView, ResolveResponse } from '$lib/types/api.gen';
	import TitleSearchPanel, { type SearchRowAt } from './TitleSearchPanel.svelte';
	import EditBeforeUsing from './EditBeforeUsing.svelte';
	import { reveal } from '$lib/ui/transitions';
	import { isAdmin } from '$lib/stores/auth';
	import { TitleEditDraft } from '$lib/stores/title-edit-draft.svelte';
	import { TitleMatchApply } from '$lib/stores/title-match-apply.svelte';

	interface Props {
		job: JobView;
		onapply?: () => void;
		/** Called with the resolve response when Apply identified the job. */
		onresolved?: (resp: ResolveResponse) => void;
		onseries?: () => void;
		initialType?: 'movie' | 'tv';
	}

	let { job, onapply, onresolved, onseries, initialType }: Props = $props();

	// Search type: the caller's hint, else the job's type (set by the Movie/TV
	// switch on the job), else TV for a disc that looks episodic.
	let searchType = $derived<'movie' | 'tv'>(
		initialType ?? (job.media_type === 'tv' || (job.media_type == null && job.looks_episodic) ? 'tv' : 'movie')
	);

	const titleApply = new TitleMatchApply();
	const draft = new TitleEditDraft();

	let canResolve = $derived(job.actions.can_resolve);

	// On a resolvable job, Apply identifies the movie via resolveJob (title/year
	// + status promotion) and saves the poster via updateJobTitle (best-effort);
	// on a non-resolvable job it falls back to poster-only (resolve would 409).
	function applyResult(c: ProviderRecordView, at: SearchRowAt) {
		const values = draft.values(c);
		return titleApply.apply(
			{
				job: () => job,
				candidate: c,
				values,
				posterIsManual: draft.posterIsManual,
				at
			},
			(resolved) => afterApply(resolved, values.isSeries)
		);
	}

	function afterApply(resolved: ResolveResponse | undefined, isSeries: boolean) {
		if (resolved) onresolved?.(resolved);
		// Episode matching only starts after a resolve; a poster-only save is a plain apply.
		if (isSeries && canResolve) onseries?.();
		else onapply?.();
	}
</script>

<TitleSearchPanel
	{searchType}
	initialQuery={job.title || ''}
	canUse={$isAdmin}
	useLabel={canResolve ? 'Use this match' : 'Use poster'}
	applying={titleApply.applying}
	onuse={applyResult}
	onreset={draft.close}
>
	{#snippet detail(current: ProviderRecordView, at: SearchRowAt)}
		{#if $isAdmin}
			<EditBeforeUsing {draft} candidate={current} />
		{/if}
		{#if titleApply.feedback && titleApply.feedback.row === at.row && titleApply.feedback.list === at.list}
			<span in:reveal class="title-search-feedback" data-tone={titleApply.feedback.type}
				>{titleApply.feedback.message}</span
			>
		{/if}
	{/snippet}
</TitleSearchPanel>

<style>
	.title-search-feedback {
		font-size: 0.75rem;
		line-height: 1rem;
	}
	.title-search-feedback[data-tone='success'] {
		color: var(--color-success-text);
	}
	.title-search-feedback[data-tone='error'] {
		color: var(--color-danger-text);
	}
</style>
