<script lang="ts">
	import type { JobView, WholeDiscRipRequest } from '$lib/types/api.gen';
	import type { ReviewGate } from '$lib/jobs/review-gate';
	import type { DiscReviewJobActions } from '$lib/stores/disc-review-job-actions.svelte';
	import { isAdmin } from '$lib/stores/auth';
	import { isRipped } from '$lib/jobs/status-groups';

	interface Props {
		/** The job whose rip the buttons start. */
		job: JobView;
		/** The review gate: whether Start is on, why it waits, and whether a failed title read swaps it for Retry. */
		gate: Pick<ReviewGate, 'canStart' | 'startBlocked' | 'titlesFailed' | 'retryPending' | 'wholeDiscOffered'>;
		/** The job actions: the busy flags the buttons disable on. */
		actions: DiscReviewJobActions;
		/** Whether this disc matched an earlier rip. */
		previouslyRipped: boolean;
		/** Called when Start rip, Rip again or Start (an already ripped disc) is pressed. */
		onstartrip: () => void;
		/** Called when Retry title read is pressed. */
		onretrytitles: () => void;
		/** Called when Rip as data disc or ISO dump is pressed. */
		onripwholedisc: (copyAs: WholeDiscRipRequest['copy_as']) => void;
		/** sm: between .btn's default and small sizes (the dashboard card). md: .btn's full size (the job page). */
		size?: 'sm' | 'md';
	}

	let {
		job,
		gate,
		actions,
		previouslyRipped,
		onstartrip,
		onretrytitles,
		onripwholedisc,
		size = 'sm'
	}: Props = $props();

	// The disc already ripped: Start saves the identity and the ripped files go
	// on to their session (the after-rip pass); no rip starts.
	let alreadyRipped = $derived(isRipped(job.status));
	let startLabel = $derived.by(() => {
		if (actions.starting) return 'Starting...';
		if (alreadyRipped) return 'Start';
		return previouslyRipped ? 'Rip again' : 'Start rip';
	});
	let startTitle = $derived.by(() => {
		if (gate.startBlocked) return gate.startBlocked;
		if (alreadyRipped) return 'Save the identity and send the ripped files on to their session';
		return previouslyRipped ? 'Rip this disc again' : 'Save the metadata and start ripping this disc';
	});
	let retryLabel = $derived.by(() => {
		if (actions.retryingTitles) return 'Retrying...';
		return gate.retryPending ? 'Retry pending...' : 'Retry title read';
	});
</script>

{#if gate.canStart && $isAdmin && (gate.titlesFailed || gate.retryPending)}
	<button
		type="button"
		onclick={onretrytitles}
		disabled={actions.retryingTitles || gate.retryPending}
		class="btn review-start-buttons-action"
		data-size={size}
		title="Read this disc's titles with MakeMKV again"
	>
		{retryLabel}
	</button>
	{#if gate.wholeDiscOffered}
		<button
			type="button"
			onclick={() => onripwholedisc('data')}
			disabled={actions.starting || actions.retryingTitles}
			class="btn review-start-buttons-action"
			data-size={size}
			title="Copy the whole disc the way a data disc rips"
		>
			Rip as data disc
		</button>
		<button
			type="button"
			onclick={() => onripwholedisc('iso')}
			disabled={actions.starting || actions.retryingTitles}
			class="btn review-start-buttons-action"
			data-size={size}
			title="Copy the whole disc as one ISO image"
		>
			ISO dump
		</button>
	{/if}
{:else if gate.canStart && $isAdmin}
	<button
		type="button"
		onclick={onstartrip}
		disabled={actions.starting || !!gate.startBlocked}
		class="btn review-start-buttons-success"
		data-size={size}
		title={startTitle}
	>
		{startLabel}
	</button>
{/if}

<style>
	/* the buttons size and colour themselves, so they look the same in any parent: a tinted fill with
	   a ring (box-shadow, no layout space) between .btn's default and .btn-sm sizes */
	.review-start-buttons-action:not(:disabled),
	.review-start-buttons-success:not(:disabled) {
		min-height: auto;
		padding: 0.375rem 0.75rem;
		font-size: 0.875rem;
		line-height: 1.25rem;
		border: 0;
	}
	.review-start-buttons-action:not(:disabled) {
		background: var(--color-primary-tint-1);
		box-shadow: 0 0 0 1px var(--color-border);
		color: var(--color-text-secondary);
	}
	.review-start-buttons-action:not(:disabled):hover {
		background: var(--color-primary-tint-2);
	}
	.review-start-buttons-success:not(:disabled) {
		background: var(--color-success);
		color: var(--color-on-success);
	}
	.review-start-buttons-success:not(:disabled):hover {
		background: var(--color-success);
		filter: brightness(0.9);
	}
	.review-start-buttons-action:not(:disabled)[data-size='md'],
	.review-start-buttons-success:not(:disabled)[data-size='md'] {
		min-height: var(--control-h);
		padding: 0.5rem 1rem;
	}
</style>
