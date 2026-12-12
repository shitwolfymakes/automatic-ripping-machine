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
	}

	let { job, gate, actions, previouslyRipped, onstartrip, onretrytitles, onripwholedisc }: Props = $props();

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
		class="btn disc-review-widget-action-btn"
		title="Read this disc's titles with MakeMKV again"
	>
		{retryLabel}
	</button>
	{#if gate.wholeDiscOffered}
		<button
			type="button"
			onclick={() => onripwholedisc('data')}
			disabled={actions.starting}
			class="btn disc-review-widget-action-btn"
			title="Copy the whole disc the way a data disc rips"
		>
			Rip as data disc
		</button>
		<button
			type="button"
			onclick={() => onripwholedisc('iso')}
			disabled={actions.starting}
			class="btn disc-review-widget-action-btn"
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
		class="btn disc-review-widget-success-btn"
		title={startTitle}
	>
		{startLabel}
	</button>
{/if}
