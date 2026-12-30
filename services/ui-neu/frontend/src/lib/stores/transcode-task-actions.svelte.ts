// The task actions of the transcoder page and the home transcode card: retry, stop, delete and the
// stop-or-delete cancel, with the error the page's feedback banner (or the card's toast) shows.
import type { TranscodeTaskView } from '$lib/types/api.gen';
import { retryTranscoderJob, deleteTranscoderJob, stopTranscoderJob } from '$lib/api/transcoder';
import { canStopTask } from '$lib/transcode/task-actions';
import { errorMessage } from '$lib/utils/errors';

export class TranscodeTaskActions {
	#reload: () => unknown;

	error = $state<string | null>(null);

	constructor(reload: () => unknown) {
		this.#reload = reload;
	}

	// A failed action (409 retry of a task no longer failed, 503 delete with
	// the dispatcher down, a network error) shows in the feedback banner, and
	// the list refreshes either way since the failure usually means it is stale.
	#run = async (action: () => Promise<unknown>, verb: string): Promise<void> => {
		this.error = null;
		try {
			await action();
		} catch (e) {
			this.error = errorMessage(e, `${verb} failed`);
		}
		this.#reload();
	};

	retry = (id: string): Promise<void> => {
		return this.#run(() => retryTranscoderJob(id), 'Retry');
	};

	// Stops without asking: the page confirms first through ConfirmDialog.
	stop = (id: string): Promise<void> => {
		return this.#run(() => stopTranscoderJob(id), 'Stop');
	};

	// Deletes without asking: the page confirms first through ConfirmDialog.
	remove = (id: string): Promise<void> => {
		return this.#run(() => deleteTranscoderJob(id), 'Delete');
	};

	// Cancels a task the way its state allows: a running one is stopped and kept as cancelled, a queued one the
	// dispatcher holds has no transcoder and is removed. The caller confirms first.
	cancel = (task: Pick<TranscodeTaskView, 'id' | 'status' | 'pool'>): Promise<void> => {
		return canStopTask(task) ? this.stop(task.id) : this.remove(task.id);
	};

	dismiss = (): void => {
		this.error = null;
	};
}
