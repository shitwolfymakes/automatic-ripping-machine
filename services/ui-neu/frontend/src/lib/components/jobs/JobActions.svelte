<script lang="ts">
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import type { IconName } from '$lib/ui/icons/icon-names';
	import { errorMessage } from '$lib/utils/errors';
	import type { JobView } from '$lib/types/api.gen';
	import { abandonJob, cancelJobTranscodes, deleteJob, ripAgain } from '$lib/api/jobs';
	import { reidentifyJob } from '$lib/api/identity';
	import { isLive, isRipped, isTranscoding } from '$lib/jobs/status-groups';
	import { onDestroy } from 'svelte';
	import { TimedFeedback } from '$lib/stores/timed-feedback.svelte';
	import ConfirmDialog from '$lib/components/shared/ConfirmDialog.svelte';
	import { removeRawOnAbandon, removeRawOnDelete } from '$lib/stores/config';
	import { PARTIAL_RIP_SUBJECT, rawFolderDeleteNote } from '$lib/jobs/raw-delete-note';

	interface Props {
		job: JobView;
		/** The page carries Abandon elsewhere (the decision banner), so this row leaves it out. */
		hideAbandon?: boolean;
		onaction?: () => void;
		ondelete?: () => void;
	}

	let { job, hideAbandon = false, onaction, ondelete }: Props = $props();

	type ActionKey = 'reidentify' | 'rip-again' | 'abandon' | 'cancel-transcode' | 'delete';
	let loading = $state<ActionKey | null>(null);
	const feedback = new TimedFeedback(3000);
	onDestroy(() => feedback.dispose());
	// The destructive action waiting on its confirm dialog, if any.
	let confirming = $state<'reidentify' | 'abandon' | 'cancel-transcode' | 'delete' | null>(null);
	// Re-identify's "discard my edits" option, reset each time its dialog opens.
	let discardManual = $state(false);

	let canAbandon = $derived(job.actions.can_abandon && !hideAbandon);
	let canCancelTranscode = $derived(job.actions.can_cancel_transcode);
	let canDelete = $derived(job.actions.can_delete);
	// A ripped disc that the previously-ripped setting would hold or reject
	// on its next insert: let it through (or start the copy already held).
	// Both wait while a transcode runs: re-identifying or ripping again would fight the encode in flight.
	let canRipAgain = $derived(isRipped(job.status) && !isTranscoding(job));
	// Identify the disc again from its stored scan, on any job still in play;
	// the backend refuses it while the disc rips.
	let canReidentify = $derived(isLive(job) && !isTranscoding(job));
	let ripping = $derived(job.status === 'ripping');

	function jobLabel(): string {
		return job.title || job.id;
	}

	// Runs one action: the busy flag, the feedback line and its 3-second
	// clear. `act` sends the request and returns the success line, or null
	// when the action handed off and shows no line (a delete with ondelete).
	async function runAction(name: ActionKey, failed: string, act: () => Promise<string | null>): Promise<void> {
		loading = name;
		feedback.clear();
		try {
			const message = await act();
			if (message === null) return;
			feedback.show('success', message);
			onaction?.();
		} catch (e) {
			feedback.show('error', errorMessage(e, failed));
		} finally {
			loading = null;
		}
	}

	async function abandon() {
		await runAction('abandon', 'Failed to abandon', async () => {
			await abandonJob(job.id, $removeRawOnAbandon);
			return 'Job abandoned';
		});
	}

	async function cancelTranscode() {
		await runAction('cancel-transcode', 'Failed to cancel transcode', async () => {
			await cancelJobTranscodes(job.id);
			return 'Transcode cancelled';
		});
	}

	async function handleRipAgain() {
		await runAction('rip-again', 'Failed to rip again', async () => {
			const out = await ripAgain(job.id);
			return out.started_job_id
				? 'Started ripping the copy waiting in the drive'
				: 'The next time this disc goes in, ARM rips it again';
		});
	}

	async function reidentify() {
		await runAction('reidentify', 'Failed to re-identify', async () => {
			await reidentifyJob(job.id, discardManual);
			return 'Identified again';
		});
	}

	function openReidentify() {
		discardManual = false;
		confirming = 'reidentify';
	}

	async function remove() {
		await runAction('delete', 'Failed to delete', async () => {
			await deleteJob(job.id, $removeRawOnDelete);
			if (ondelete) {
				ondelete();
				return null;
			}
			return 'Job deleted';
		});
	}

	// The confirm dialog's wording and the action it runs, per action.
	const CONFIRMS = {
		reidentify: {
			title: 'Re-identify',
			message: (label: string) =>
				`Identify "${label}" again from its disc scan? Titles, episodes and roles you set yourself stay unless you discard them.`,
			confirmLabel: 'Re-identify',
			variant: 'primary',
			run: reidentify
		},
		abandon: {
			title: 'Abandon job',
			message: (label: string) =>
				`Abandon job "${label}"? ${rawFolderDeleteNote($removeRawOnAbandon, PARTIAL_RIP_SUBJECT)}`,
			confirmLabel: 'Abandon',
			variant: 'danger',
			run: abandon
		},
		'cancel-transcode': {
			title: 'Cancel transcode',
			message: (label: string) => `Cancel the transcodes of job "${label}"?`,
			confirmLabel: 'Cancel transcode',
			variant: 'danger',
			run: cancelTranscode
		},
		delete: {
			title: 'Delete job',
			message: (label: string) =>
				`Delete job "${label}"? ${rawFolderDeleteNote($removeRawOnDelete)} This cannot be undone.`,
			confirmLabel: 'Delete',
			variant: 'danger',
			run: remove
		}
	} as const;

	function confirmPending(kind: keyof typeof CONFIRMS) {
		confirming = null;
		CONFIRMS[kind].run();
	}

	// Each action's icon at rest; the one running draws the spinning loader.
	const ACTION_ICON: Record<ActionKey, IconName> = {
		reidentify: 'refresh',
		'rip-again': 'rip',
		abandon: 'ban',
		'cancel-transcode': 'minus-circle',
		delete: 'trash'
	};
	function actionIcon(key: ActionKey): IconName {
		return loading === key ? 'loader' : ACTION_ICON[key];
	}
</script>

{#if canAbandon || canCancelTranscode || canDelete || canRipAgain || canReidentify}
	<div class="cluster job-actions-row">
		{#if canReidentify}
			<button
				type="button"
				onclick={openReidentify}
				disabled={loading !== null || ripping}
				class="btn"
				title={ripping ? 'Not while the disc is ripping' : 'Identify this disc again from its scan'}
			>
				<Glyph name={actionIcon('reidentify')} class="h-4.5 w-4.5" />{loading === 'reidentify'
					? 'Re-identifying...'
					: 'Re-identify'}
			</button>
		{/if}
		{#if canRipAgain}
			<button
				type="button"
				onclick={handleRipAgain}
				disabled={loading !== null}
				class="btn"
				title="Rip this disc again even though it was ripped before"
			>
				<Glyph name={actionIcon('rip-again')} class="h-4.5 w-4.5" />{loading === 'rip-again'
					? 'Working...'
					: 'Rip again'}
			</button>
		{/if}
		{#if canAbandon}
			<button
				type="button"
				onclick={() => (confirming = 'abandon')}
				disabled={loading !== null}
				class="btn btn-warning"
			>
				<Glyph name={actionIcon('abandon')} class="h-4.5 w-4.5" />{loading === 'abandon' ? 'Abandoning...' : 'Abandon'}
			</button>
		{/if}
		{#if canCancelTranscode}
			<button
				type="button"
				onclick={() => (confirming = 'cancel-transcode')}
				disabled={loading !== null}
				class="btn btn-danger"
			>
				<Glyph name={actionIcon('cancel-transcode')} class="h-4.5 w-4.5" />{loading === 'cancel-transcode'
					? 'Cancelling...'
					: 'Cancel transcode'}
			</button>
		{/if}
		{#if canDelete}
			<button type="button" onclick={() => (confirming = 'delete')} disabled={loading !== null} class="btn btn-danger">
				<Glyph name={actionIcon('delete')} class="h-4.5 w-4.5" />{loading === 'delete' ? 'Deleting...' : 'Delete'}
			</button>
		{/if}
		{#if feedback.current}
			<span class="job-actions-feedback" data-tone={feedback.current.type}>
				{feedback.current.message}
			</span>
		{/if}
	</div>
{/if}

{#if confirming}
	{@const kind = confirming}
	<ConfirmDialog
		open
		title={CONFIRMS[kind].title}
		message={CONFIRMS[kind].message(jobLabel())}
		confirmLabel={CONFIRMS[kind].confirmLabel}
		variant={CONFIRMS[kind].variant}
		onconfirm={() => confirmPending(kind)}
		oncancel={() => (confirming = null)}
	>
		{#if kind === 'reidentify'}
			<label class="field field-row">
				<input type="checkbox" bind:checked={discardManual} />
				<span>Discard my edits</span>
			</label>
		{/if}
	</ConfirmDialog>
{/if}

<style>
	.job-actions-row {
		gap: 0.375rem;
	}
	.job-actions-feedback {
		font-size: 0.75rem;
		line-height: 1rem;
	}
	.job-actions-feedback[data-tone='success'] {
		color: var(--color-success-text);
	}
	.job-actions-feedback[data-tone='error'] {
		color: var(--color-danger-text);
	}
</style>
