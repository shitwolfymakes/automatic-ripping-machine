// A job's episode identity as the Match episodes tab shows it, with each
// track's output name. A response for a job the panel no longer shows is
// dropped.
import { fetchIdentity } from '$lib/api/identity';
import { fetchNamingPreview } from '$lib/api/jobs';
import { outputNames, type OutputNames } from '$lib/episodes/output-names';
import type { IdentityView } from '$lib/types/api.gen';
import { errorMessage } from '$lib/utils/errors';

export class EpisodeIdentity {
	identity = $state<IdentityView | null>(null);
	/** The session's output folder and each track's name in it; null when no session is routed. */
	output = $state<OutputNames | null>(null);
	loadError = $state<string | null>(null);
	/** A load has finished, whether or not it failed. */
	loaded = $state(false);
	readonly #currentJobId: () => string;

	/** `currentJobId` names the job the panel shows now. */
	constructor(currentJobId: () => string) {
		this.#currentJobId = currentJobId;
	}

	/** Loads the job's identity, then its output names. A failed identity
	 * load keeps its message; a failed naming preview keeps the names it had. */
	load = async (jobId: string): Promise<void> => {
		try {
			const next = await fetchIdentity(jobId);
			if (this.#currentJobId() !== jobId) return;
			this.identity = next;
			this.loadError = null;
		} catch (e) {
			if (this.#currentJobId() !== jobId) return;
			this.loadError = errorMessage(e, 'Could not load episodes');
		}
		this.loaded = true;
		try {
			const preview = await fetchNamingPreview(jobId);
			if (this.#currentJobId() !== jobId) return;
			this.output = outputNames(preview);
		} catch {
			/* output names are a nicety */
		}
	};

	/** Drops everything, for a panel handed another job. */
	reset = (): void => {
		this.identity = null;
		this.loaded = false;
		this.loadError = null;
		this.output = null;
	};
}
