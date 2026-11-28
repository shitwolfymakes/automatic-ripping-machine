// The review card's job actions: cancel, delete, start the rip, pause the
// countdown and the outcomes of a failed MakeMKV title read, with each one's
// busy flag, the delete confirmation and the error banner's message.
import type { JobView, WholeDiscRipRequest } from '$lib/types/api.gen';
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
import { cancelIsoRip } from '$lib/api/iso';
import { errorMessage } from '$lib/utils/errors';

/** What the card does once an action lands. */
interface JobActionCallbacks {
	/** The card leaves the dashboard. */
	dismiss: () => void;
	/** The dashboard reloads. */
	refresh: () => void;
}

// Whether the job carries an identity a start should save first.
function hasIdentityToSave(job: JobView): boolean {
	return job.metadata_json?.flags?.unidentified !== true && (job.title ?? '').trim() !== '';
}

export class DiscReviewJobActions {
	cancelling = $state(false);
	deleting = $state(false);
	starting = $state(false);
	retryingTitles = $state(false);
	pauseBusy = $state(false);
	confirmDelete = $state(false);
	errorMessage = $state<string | null>(null);

	readonly #done: JobActionCallbacks;

	constructor(done: JobActionCallbacks) {
		this.#done = done;
	}

	cancel = async (job: JobView | undefined, fromIso: boolean): Promise<void> => {
		if (!job) return;
		this.cancelling = true;
		this.errorMessage = null;
		try {
			if (fromIso && job.drive_id) {
				await cancelIsoRip(job.drive_id);
			} else {
				await abandonJob(job.id);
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
	// delete instead. Raw files stay on disk, as on the job page.
	remove = async (job: JobView | undefined): Promise<void> => {
		if (!job) return;
		this.confirmDelete = false;
		this.deleting = true;
		this.errorMessage = null;
		try {
			await deleteJob(job.id);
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
			this.errorMessage = 'A title is required to start. Open Info or Search to set one.';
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
	// the dashboard; the disc is on its way.
	#launch = async (start: () => Promise<unknown>): Promise<void> => {
		this.starting = true;
		this.errorMessage = null;
		try {
			await start();
			this.#done.dismiss();
			this.#done.refresh();
		} catch (e) {
			this.errorMessage = errorMessage(e, 'Failed to start the rip');
		} finally {
			this.starting = false;
		}
	};

	// Read the titles of a disc MakeMKV could not read again; the card stays, its title read pending.
	retryTitles = async (job: JobView | undefined, reload: () => void): Promise<void> => {
		if (!job) return;
		this.retryingTitles = true;
		this.errorMessage = null;
		try {
			await retryTitlesRead(job.id);
			reload();
			this.#done.refresh();
		} catch (e) {
			this.errorMessage = errorMessage(e, 'Failed to retry the title read');
		} finally {
			this.retryingTitles = false;
		}
	};

	// Rip a disc MakeMKV could not read whole, as a data disc or an ISO image; the disc is on its way.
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

	dismissError = (): void => {
		this.errorMessage = null;
	};
}
