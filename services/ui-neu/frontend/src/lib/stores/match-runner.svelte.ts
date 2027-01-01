// The Match episodes tab's match runs: a preview or an apply sent for
// the job on screen, the preview it left and the request behind it, and
// the error line of the last failed action with its retry.
import { ApiError } from '$lib/api/client';
import { matchIdentity } from '$lib/api/identity';
import type { MatchPreview, MatchRequest } from '$lib/types/api.gen';
import { shortSourceLabel } from '$lib/episodes/sources';
import { errorMessage } from '$lib/utils/errors';

/** What a run needs from the panel. */
interface MatchRunHost {
	/** The job the panel shows now; a run for another job is dropped. */
	jobId: () => string;
	/** The label of the source whose placement is on screen, or null. */
	placementLabel: () => string | null;
	/** Closes the Fix match form, once an apply has landed. */
	closeForm: () => void;
	/** Reloads what the panel shows, once an apply has been recorded. */
	reload: () => Promise<void>;
}

// The backend's statuses for a provider that failed (502) or is backing off
// (503); every other status is ARM's own answer, not the provider's.
const PROVIDER_FAILURE_STATUSES = new Set([502, 503]);

/** The error line of a run that failed, naming who failed: the provider
 * (an error outcome, or the backend's provider statuses), ARM's server (any
 * other status, with its detail when it sent one), or the connection (the
 * request never reached the server, so an apply may or may not have landed). */
function matchErrorLine(label: string, error: unknown, placementLabel: string | null, apply: boolean): string {
	const still = placementLabel
		? ` the placement below is still ${placementLabel}'s.`
		: ' the placement below is unchanged.';
	const verb = apply ? 'apply' : 'preview';
	if (error instanceof ApiError && !PROVIDER_FAILURE_STATUSES.has(error.status)) {
		const reason = detailOf(error) ?? `ARM's server hit an error (HTTP ${error.status})`;
		return `Couldn't ${verb} the match: ${reason}. Nothing changed;${still}`;
	}
	if (error instanceof TypeError) {
		return apply
			? "Couldn't reach ARM's server to apply the match. Reload to see whether it was applied."
			: "Couldn't reach ARM's server to preview the match.";
	}
	return `${label} didn't answer (${errorMessage(error, 'error')}). Nothing changed;${still}`;
}

/** The backend's own detail on a failed response, or null when it sent none
 * (the message is then the bare "API {status}: {statusText}"). */
function detailOf(error: ApiError): string | null {
	const detail = (error.body as { detail?: unknown } | null)?.detail;
	return typeof detail === 'string' && detail.trim() ? detail : null;
}

export class MatchRunner {
	preview = $state<MatchPreview | null>(null);
	previewSource = $state<string | null>(null);
	busy = $state(false);
	/** The error line under the form. Clear episodes writes it too, through
	 * fail. */
	error = $state<string | null>(null);
	// What Try again on the error line runs: the action that failed.
	#retry: (() => unknown) | null = null;
	// The request that produced the preview on screen: Apply sends exactly it.
	// previewSeq invalidates a preview still in flight when the form changes.
	#previewRequest: MatchRequest | null = null;
	#previewSeq = 0;
	readonly #host: MatchRunHost;

	constructor(host: MatchRunHost) {
		this.#host = host;
	}

	/** Drops the preview on screen and any still in flight, and the error
	 * line. */
	drop = (): void => {
		this.#previewSeq++;
		this.#previewRequest = null;
		this.preview = null;
		this.previewSource = null;
		this.error = null;
		this.#retry = null;
	};

	/** Forgets every run, for a panel handed another job. */
	reset = (): void => {
		this.drop();
	};

	/** Shows an action's failure on the error line; Try again runs `retry`. */
	fail = (message: string, retry: () => unknown): void => {
		this.error = message;
		this.#retry = retry;
	};

	/** Runs the action whose failure is on the error line again. */
	retry = (): void => {
		this.#retry?.();
	};

	/** Sends a preview or an apply and keeps what it leaves. */
	run = async (req: MatchRequest): Promise<void> => {
		this.busy = true;
		this.error = null;
		const label = shortSourceLabel(req.source);
		const jobId = this.#host.jobId();
		const seq = ++this.#previewSeq;
		// A preview is stale once the form (or the job) changed while it ran.
		const stale = () => this.#host.jobId() !== jobId || (!req.apply && seq !== this.#previewSeq);
		try {
			const out = await matchIdentity(jobId, req);
			if (stale()) return;
			const failed = out.outcomes?.find((o) => o.status === 'error');
			if (failed) {
				// An apply records its source even when that source failed: reload
				// so the stored state shows, then report the failure.
				if (req.apply) {
					await this.#host.reload();
				}
				if (stale()) return;
				throw new Error(failed.detail ?? 'error');
			}
			await this.#keep(req, out);
		} catch (e) {
			if (stale()) return;
			this.fail(matchErrorLine(label, e, this.#host.placementLabel(), req.apply ?? false), () => this.run(req));
		} finally {
			this.busy = false;
		}
	};

	/** Keeps what a run that landed leaves: an apply drops the preview,
	 * closes the form and reloads; a preview goes on screen. */
	#keep = async (req: MatchRequest, out: MatchPreview): Promise<void> => {
		if (req.apply) {
			this.drop();
			this.#host.closeForm();
			await this.#host.reload();
		} else {
			this.preview = out;
			this.previewSource = req.source ?? null;
			this.#previewRequest = req;
		}
	};

	/** Applies the request behind the preview on screen. */
	applyPreview = (): Promise<void> | undefined => {
		if (this.#previewRequest) return this.run({ ...this.#previewRequest, apply: true });
	};
}
