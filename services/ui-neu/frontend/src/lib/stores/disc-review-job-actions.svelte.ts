// The review card's job actions: cancel, delete, start the rip, pause the
// countdown and the outcomes of a failed MakeMKV title read, with each one's
// busy flag, the delete confirmation and the error banner's message.
import type { JobView, RipMethod, TitlesReadView, WholeDiscRipRequest } from '$lib/types/api.gen';
import {
	abandonJob,
	deleteJob,
	patchJob,
	startWaitingJob,
	pauseWaitingJob,
	resolveJob,
	retryTitlesRead,
	ripWholeDisc
} from '$lib/api/jobs';
import { ApiError } from '$lib/api/client';
import { cancelIsoRip } from '$lib/api/iso';
import { errorMessage } from '$lib/utils/errors';

/** What the card does once an action lands. */
interface JobActionCallbacks {
	/** The card leaves the dashboard. */
	dismiss: () => void;
	/** What shows the job reloads. A start stays busy until a returned promise settles. */
	refresh: () => void | Promise<void>;
}

// Whether the job carries an identity a start should save first.
function hasIdentityToSave(job: JobView): boolean {
	return job.metadata_json?.flags?.unidentified !== true && (job.title ?? '').trim() !== '';
}

export class DiscReviewJobActions {
	cancelling = $state(false);
	deleting = $state(false);
	starting = $state(false);
	pauseBusy = $state(false);
	retryingTitles = $state(false);
	// A title read this card asked for: the card shows it pending, not failed,
	// until the backend's state catches up.
	titlesRetryPending = $state(false);
	confirmDelete = $state(false);
	// Cancel abandons, which the remove_raw_on_abandon setting may turn into
	// removing the partial rip, so it asks first like Delete.
	confirmCancel = $state(false);
	errorMessage = $state<string | null>(null);

	readonly #done: JobActionCallbacks;

	constructor(done: JobActionCallbacks) {
		this.#done = done;
	}

	// `deleteRaw` is what the confirmation said happens to the raw files (null: the setting was not known).
	cancel = async (job: JobView | undefined, fromIso: boolean, deleteRaw: boolean | null): Promise<void> => {
		// Close the confirmation first: a job that vanished while it was open
		// must not leave it stuck.
		this.confirmCancel = false;
		if (!job) return;
		this.cancelling = true;
		this.errorMessage = null;
		try {
			if (fromIso && job.drive_id) {
				await cancelIsoRip(job.drive_id, deleteRaw);
			} else {
				await abandonJob(job.id, deleteRaw);
			}
			this.#done.dismiss();
			this.#done.refresh();
		} catch (e) {
			this.errorMessage = errorMessage(e, 'Failed to cancel the job');
		} finally {
			this.cancelling = false;
		}
	};

	// A rip that already finished cannot be abandoned; the backend offers
	// delete instead.
	remove = async (job: JobView | undefined, deleteRaw: boolean | null): Promise<void> => {
		this.confirmDelete = false;
		if (!job) return;
		this.deleting = true;
		this.errorMessage = null;
		try {
			await deleteJob(job.id, deleteRaw);
			this.#done.dismiss();
			this.#done.refresh();
		} catch (e) {
			this.errorMessage = errorMessage(e, 'Failed to delete the job');
		} finally {
			this.deleting = false;
		}
	};

	// Action-row "Start rip". At the review gate a disc with no identity to save
	// (no title, or an unidentified miss) starts directly with whatever identity
	// it has. Otherwise resolving the job's current identity (title/year/disc,
	// preferring the freshly-loaded detail) is the save — it also unblocks the
	// parked ripper for an awaiting_user_id disc — and an awaiting_review disc is
	// then skipped past its countdown via rip-start-review.
	startRip = async (
		job: JobView | undefined,
		detailJob: JobView | undefined,
		isReviewGate: () => boolean
	): Promise<void> => {
		if (!job) return;
		const j = detailJob ?? job;
		if (isReviewGate() && !hasIdentityToSave(j)) {
			await this.#launch(() => startWaitingJob(job.id));
			return;
		}
		await this.#identifyThenStart(job, j, isReviewGate);
	};

	#identifyThenStart = async (job: JobView, j: JobView, isReviewGate: () => boolean): Promise<void> => {
		const startTitle = (j.title ?? '').trim();
		if (!startTitle) {
			this.errorMessage = 'Set a title before starting.';
			return;
		}
		await this.#launch(async () => {
			await resolveJob(job.id, {
				title: startTitle,
				year: j.year ?? null,
				disc_number: j.disc_number ?? null,
				disc_total: j.disc_total ?? null
			});
			if (isReviewGate()) {
				await startWaitingJob(job.id);
			}
		});
	};

	// Runs a start with the busy flag and error banner, then the card leaves
	// the dashboard; the disc is on its way. Where the job stays on screen (the
	// job page) the flag holds through the reload, so Start cannot be pressed
	// again on the job as it was before it started.
	#launch = async (start: () => Promise<unknown>): Promise<void> => {
		this.starting = true;
		this.errorMessage = null;
		try {
			await start();
			this.#done.dismiss();
			await this.#done.refresh();
		} catch (e) {
			this.errorMessage = errorMessage(e, 'Failed to start the rip');
		} finally {
			this.starting = false;
		}
	};

	// Read the titles again. The card stays, its title read pending; reload is
	// the one refresh, so it covers everything that shows the job. A 409 whose
	// reload finds the read pending means a read is already running, so the card
	// shows it pending instead of an error.
	retryTitles = async (
		job: JobView | undefined,
		reload: () => Promise<TitlesReadView['state'] | undefined>
	): Promise<void> => {
		if (!job) return;
		this.retryingTitles = true;
		this.errorMessage = null;
		try {
			await retryTitlesRead(job.id);
			this.titlesRetryPending = true;
			await reload();
		} catch (e) {
			await this.#retryRefused(e, reload);
		} finally {
			this.retryingTitles = false;
		}
	};

	#retryRefused = async (e: unknown, reload: () => Promise<TitlesReadView['state'] | undefined>): Promise<void> => {
		if (e instanceof ApiError && e.status === 409 && (await reload()) === 'pending') {
			this.titlesRetryPending = true;
			return;
		}
		this.errorMessage = errorMessage(e, 'Failed to retry the title read');
	};

	// Copy the whole disc as a data disc or an ISO image; the card leaves the
	// dashboard as the rip starts.
	ripWholeDisc = async (job: JobView | undefined, copyAs: WholeDiscRipRequest['copy_as']): Promise<void> => {
		if (!job) return;
		await this.#launch(() => ripWholeDisc(job.id, copyAs));
	};

	setPaused = async (job: JobView | undefined, paused: boolean): Promise<void> => {
		if (!job) return;
		this.pauseBusy = true;
		this.errorMessage = null;
		try {
			await pauseWaitingJob(job.id, paused);
			this.#done.refresh();
		} catch (e) {
			this.errorMessage = errorMessage(e, 'Failed to update pause');
		} finally {
			this.pauseBusy = false;
		}
	};

	// One version per film or every version: the job's own policy, which re-ticks the set members.
	setVersions = async (job: JobView | undefined, one: boolean): Promise<void> => {
		if (!job) return;
		this.errorMessage = null;
		try {
			await patchJob(job.id, { tick_one_version: one });
			this.#done.refresh();
		} catch (e) {
			this.errorMessage = errorMessage(e, 'Failed to change the versions to rip');
		}
	};

	// How this disc rips, whatever the settings say; null follows the settings again.
	setRipMethod = async (job: JobView | undefined, method: RipMethod | null): Promise<void> => {
		if (!job) return;
		this.errorMessage = null;
		try {
			await patchJob(job.id, { rip_method: method });
			await this.#done.refresh();
		} catch (e) {
			this.errorMessage = errorMessage(e, 'Failed to change how the disc rips');
		}
	};

	dismissError = (): void => {
		this.errorMessage = null;
	};
}
