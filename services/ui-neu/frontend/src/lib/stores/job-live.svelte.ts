// One live-progress store keyed by job id.
//
// A surface calls `jobLive.watch(job)` (in an $effect, so it re-runs when the
// job's status changes) and reads `jobLive.get(job.id)`. Every topic is
// reference-counted, so overlapping surfaces never drop each other's feed.
//
// Rip: follows ripper.progress.{job} while a watched job is ripping; the same messages also fill
// each track's own sample (ripTrack).
// Transcode: follows transcode.progress.{task} for each in-progress task of a
// watched job (found from the dashboard store's active_transcodes rows) and for
// every task passed to followTask.
// Staging: follows staging.progress.{track} for each track passed to followStage.
import { untrack } from 'svelte';
import { wsClient } from '$lib/api/ws';
import { dashboard } from '$lib/stores/dashboard';
import type { JobView, TranscodeTaskView } from '$lib/types/api.gen';
import { shownPct, type PctHighWater } from '$lib/jobs/high-water';
import { currentRipSample, jobRipFallback } from '$lib/jobs/rip-progress';
import {
	createRipFeed,
	estimateEtaSeconds,
	ripTrackSample,
	stageSample,
	transcodeSample,
	type LiveSample
} from '$lib/live/feeds';

export interface TaskLive extends LiveSample {
	taskId: string;
}

/** What a track's rip row draws (see `ripDrawn`). */
export interface RipDrawn {
	sample: LiveSample | null;
	/** The attempt the track's own sample belongs to; null when the job-level sample, or nothing, is drawn. A
	 * number, so an effect noting the drawn percent against it reruns only when either changes. */
	attempt: number | null;
}

export interface JobLive {
	rip: LiveSample | null;
	transcode: TaskLive | null;
}

/** For tests and skeletons: nothing live. */
export const EMPTY_LIVE: JobLive = { rip: null, transcode: null };

type Payload = Record<string, unknown>;
type RipFeed = ReturnType<typeof createRipFeed>;
type TopicHandler = Parameters<typeof wsClient.subscribe>[1];

class RefCountedTopics {
	#held = new Map<string, { count: number; off: () => void }>();

	acquire(topic: string, handler: TopicHandler): void {
		const held = this.#held.get(topic);
		if (held) held.count++;
		else this.#held.set(topic, { count: 1, off: wsClient.subscribe(topic, handler) });
	}

	/** Drop one hold; true when that was the last one and the topic closed. */
	release(topic: string): boolean {
		const held = this.#held.get(topic);
		if (!held || --held.count > 0) return false;
		held.off();
		this.#held.delete(topic);
		return true;
	}
}

/** A task row as a sample; its ETA falls back to an estimate from started_at. */
function rowSample(row: TranscodeTaskView): LiveSample {
	return {
		pct: row.progress_pct,
		etaSeconds: row.eta_seconds ?? estimateEtaSeconds(row.started_at, row.progress_pct, Date.now()),
		fps: row.fps ?? null,
		avgFps: row.avg_fps ?? null,
		pass: row.current_pass ?? null,
		bytesDone: null,
		bytesTotal: null,
		rateBps: null,
		trackId: null
	};
}

/** Live fields win when non-null; the row fills the rest. */
function mergeSamples(live: LiveSample, fallback: LiveSample): LiveSample {
	const reported: Partial<LiveSample> = Object.fromEntries(Object.entries(live).filter(([, value]) => value !== null));
	return { ...fallback, ...reported };
}

function mergeTask(
	taskId: string,
	live: LiveSample | undefined,
	row: TranscodeTaskView | null | undefined
): TaskLive | null {
	if (!row) return live ? { ...live, taskId } : null;
	return { ...(live ? mergeSamples(live, rowSample(row)) : rowSample(row)), taskId };
}

export class JobLiveStore {
	#rip = $state<Record<string, LiveSample>>({});
	#samples = $state<Record<string, LiveSample>>({});
	/**
	 * track id -> last staging sample, kept past an unfollow so a remount draws it at once. It carries
	 * its attempt, so a later attempt never draws it. Like the high-water below it goes with the job's
	 * last unwatch: a row that leaves the page (staged, released) can't be told from a remount, and the
	 * entries are bounded by the tracks of the watched jobs.
	 */
	#stages = $state<Record<string, LiveSample>>({});
	/** track id -> highest stage percent drawn in its current attempt, with the job that shows it */
	#stageHighWater = $state<Record<string, PctHighWater & { jobId: string }>>({});
	/** track id -> last per-track rip sample, with the job whose rip subscription filled it */
	#ripTracks = $state<Record<string, { jobId: string; sample: LiveSample }>>({});
	/** track id -> highest rip percent drawn in its current attempt, with the job that shows it */
	#ripHighWater = $state<Record<string, PctHighWater & { jobId: string }>>({});
	/** job id -> true once one of its rip frames carried per-track figures (`track_pct`) */
	#ripSendsTrackFigures = $state<Record<string, true>>({});
	#rows = $state<TranscodeTaskView[]>([]);

	#topics = new RefCountedTopics();
	// eslint-disable-next-line svelte/prefer-svelte-reactivity -- bookkeeping, never rendered
	#ripFeeds = new Map<string, RipFeed>();
	/** watched job id -> watcher count */
	// eslint-disable-next-line svelte/prefer-svelte-reactivity -- bookkeeping, never rendered
	#watchedJobs = new Map<string, number>();
	/** task ids held on behalf of watched jobs */
	// eslint-disable-next-line svelte/prefer-svelte-reactivity -- bookkeeping, never rendered
	#heldTasks = new Set<string>();
	#offDashboard: (() => void) | null = null;

	/**
	 * Follow a job's live progress; returns the unwatch. Untracked, so a caller's
	 * $effect depends only on its own arguments, never on dashboard updates.
	 */
	watch = (job: Pick<JobView, 'id' | 'status'>): (() => void) => {
		untrack(() => this.#startWatch(job));
		const ripping = job.status === 'ripping';
		let done = false;
		return () => {
			if (done) return;
			done = true;
			untrack(() => this.#stopWatch(job.id, ripping));
		};
	};

	/** Follow one transcode task by id (TranscodeCard); returns the unfollow. */
	followTask = (taskId: string): (() => void) => {
		untrack(() => {
			this.#ensureDashboard();
			this.#acquireTask(taskId);
		});
		let done = false;
		return () => {
			if (done) return;
			done = true;
			untrack(() => this.#releaseTask(taskId));
		};
	};

	/** Follow one track's staging copy by id (TrackStageRow); returns the unfollow. */
	followStage = (trackId: string): (() => void) => {
		untrack(() => this.#acquireStage(trackId));
		let done = false;
		return () => {
			if (done) return;
			done = true;
			untrack(() => this.#releaseStage(trackId));
		};
	};

	/** The live staging sample for a track, or null before its first report; reactive. */
	stage = (trackId: string): LiveSample | null => this.#stages[trackId] ?? null;

	/** The highest stage percent drawn for a track in its current attempt; reactive. */
	stageHighWater = (trackId: string): PctHighWater | undefined => this.#stageHighWater[trackId];

	/** Raise a track's high-water to what is drawn now (a new attempt starts over); untracked. */
	noteStagePct = (jobId: string, trackId: string, attempts: number, pct: number | null): void => {
		untrack(() => {
			const next = shownPct(this.#stageHighWater[trackId], attempts, pct);
			this.#stageHighWater = { ...this.#stageHighWater, [trackId]: { ...next, jobId } };
		});
	};

	/** The latest per-track rip sample for a track, or null before its first report; reactive. */
	ripTrack = (trackId: string): LiveSample | null => this.#ripTracks[trackId]?.sample ?? null;

	/** Whether any rip frame of the job carried per-track figures since its rip feed started; reactive. */
	ripSendsTrackFigures = (jobId: string): boolean => this.#ripSendsTrackFigures[jobId] === true;

	/** The highest rip percent drawn for a track in its current attempt; reactive. */
	ripHighWater = (trackId: string): PctHighWater | undefined => this.#ripHighWater[trackId];

	/** What a track's rip row draws on its `attempts`-th attempt: its own current sample at no less than its
	 * high-water percent, else the job-level sample naming it (a rip that sends no per-track figures); with the
	 * attempt the track's own sample belongs to, so a row can note the drawn percent against it. Reactive. */
	ripDrawn = (jobId: string, trackId: string, attempts: number): RipDrawn => {
		const current = currentRipSample(this.ripTrack(trackId), attempts);
		if (current) {
			const pct = shownPct(this.ripHighWater(trackId), current.attempts, current.live.pct).pct;
			return { sample: { ...current.live, pct }, attempt: current.attempts };
		}
		const sample = jobRipFallback(this.get(jobId).rip, this.ripSendsTrackFigures(jobId), trackId);
		return { sample, attempt: null };
	};

	/** Raise a track's rip high-water to what is drawn now (a new attempt starts over); untracked. */
	noteRipPct = (jobId: string, trackId: string, attempts: number, pct: number | null): void => {
		untrack(() => {
			const next = shownPct(this.#ripHighWater[trackId], attempts, pct);
			this.#ripHighWater = { ...this.#ripHighWater, [trackId]: { ...next, jobId } };
		});
	};

	/** The live record for a job; reactive. */
	get = (jobId: string): JobLive => {
		return { rip: this.#rip[jobId] ?? null, transcode: this.#transcodeFor(jobId) };
	};

	/** One task's live record merged over its row (when given); reactive. */
	task = (taskId: string, row?: TranscodeTaskView | null): TaskLive | null => {
		return mergeTask(taskId, this.#samples[taskId], row);
	};

	#startWatch(job: Pick<JobView, 'id' | 'status'>): void {
		this.#ensureDashboard();
		this.#watchedJobs.set(job.id, (this.#watchedJobs.get(job.id) ?? 0) + 1);
		if (job.status === 'ripping') this.#acquireRip(job.id);
		this.#reconcileTasks();
	}

	#stopWatch(jobId: string, ripping: boolean): void {
		if (ripping) this.#releaseRip(jobId);
		this.#unwatchJob(jobId);
	}

	#transcodeFor(jobId: string): TaskLive | null {
		const row = this.#rows.find((t) => t.job_id === jobId && t.status === 'in_progress');
		return row ? this.task(row.id, row) : null;
	}

	#acquireRip(jobId: string): void {
		const topic = `ripper.progress.${jobId}`;
		let feed = this.#ripFeeds.get(jobId);
		if (!feed) {
			feed = createRipFeed();
			this.#ripFeeds.set(jobId, feed);
		}
		const ownFeed = feed;
		this.#topics.acquire(topic, (env) => this.#onRip(jobId, ownFeed, env.payload));
	}

	#releaseRip(jobId: string): void {
		if (!this.#topics.release(`ripper.progress.${jobId}`)) return;
		this.#ripFeeds.delete(jobId);
		this.#rip = Object.fromEntries(Object.entries(this.#rip).filter(([id]) => id !== jobId));
		this.#ripTracks = Object.fromEntries(Object.entries(this.#ripTracks).filter(([, t]) => t.jobId !== jobId));
		this.#ripHighWater = Object.fromEntries(Object.entries(this.#ripHighWater).filter(([, m]) => m.jobId !== jobId));
		this.#ripSendsTrackFigures = Object.fromEntries(
			Object.entries(this.#ripSendsTrackFigures).filter(([id]) => id !== jobId)
		);
	}

	#onRip(jobId: string, feed: RipFeed, payload: Payload): void {
		this.#rip = { ...this.#rip, [jobId]: feed(payload, Date.now()) };
		const track = ripTrackSample(payload);
		if (!track) return;
		if (!this.#ripSendsTrackFigures[jobId])
			this.#ripSendsTrackFigures = { ...this.#ripSendsTrackFigures, [jobId]: true };
		if (track.trackId) this.#ripTracks = { ...this.#ripTracks, [track.trackId]: { jobId, sample: track } };
	}

	#acquireTask(taskId: string): void {
		this.#topics.acquire(`transcode.progress.${taskId}`, (env) => {
			this.#samples = { ...this.#samples, [taskId]: transcodeSample(env.payload) };
		});
	}

	#releaseTask(taskId: string): void {
		if (!this.#topics.release(`transcode.progress.${taskId}`)) return;
		this.#samples = Object.fromEntries(Object.entries(this.#samples).filter(([id]) => id !== taskId));
	}

	#acquireStage(trackId: string): void {
		this.#topics.acquire(`staging.progress.${trackId}`, (env) => {
			this.#stages = { ...this.#stages, [trackId]: stageSample(env.payload) };
		});
	}

	#releaseStage(trackId: string): void {
		this.#topics.release(`staging.progress.${trackId}`);
	}

	#unwatchJob(jobId: string): void {
		const remaining = (this.#watchedJobs.get(jobId) as number) - 1; // guarded: unwatch runs once per watch
		if (remaining > 0) {
			this.#watchedJobs.set(jobId, remaining);
			return;
		}
		this.#watchedJobs.delete(jobId);
		this.#dropStages(jobId);
		this.#reconcileTasks();
	}

	/** Forget a job's staging samples and high-water marks once nothing watches it. */
	#dropStages(jobId: string): void {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- local lookup, never stored
		const tracks = new Set(
			Object.entries(this.#stageHighWater)
				.filter(([, mark]) => mark.jobId === jobId)
				.map(([trackId]) => trackId)
		);
		const without = <T>(rec: Record<string, T>): Record<string, T> =>
			Object.fromEntries(Object.entries(rec).filter(([id]) => !tracks.has(id)));
		this.#stageHighWater = without(this.#stageHighWater);
		this.#stages = without(this.#stages);
	}

	#ensureDashboard(): void {
		if (this.#offDashboard) return;
		this.#offDashboard = dashboard.subscribe((d) => {
			this.#rows = d.active_transcodes ?? [];
			this.#reconcileTasks();
		});
	}

	/** Hold exactly the task topics for watched jobs' in-progress tasks. */
	#reconcileTasks(): void {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- local lookup, never stored
		const wanted = new Set(
			this.#rows
				.filter((t) => t.status === 'in_progress' && t.job_id && this.#watchedJobs.has(t.job_id))
				.map((t) => t.id)
		);
		for (const id of [...this.#heldTasks].filter((held) => !wanted.has(held))) {
			this.#releaseTask(id);
			this.#heldTasks.delete(id);
		}
		for (const id of [...wanted].filter((w) => !this.#heldTasks.has(w))) {
			this.#acquireTask(id);
			this.#heldTasks.add(id);
		}
	}
}

export const jobLive = new JobLiveStore();
