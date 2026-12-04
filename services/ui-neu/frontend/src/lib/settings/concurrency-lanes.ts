import type { GpuView } from '$lib/types/api.gen';

/** Settings > Transcoding > Transcode concurrency: how the three lane limits
 *  (GPU video, CPU video, audio) add up against the global ceiling
 *  (`max_parallel_transcodes`). A disabled card is not in the GPU lane at
 *  all: no row, and its limit is in no total. */

type LaneCard = Pick<GpuView, 'id' | 'enabled' | 'max_concurrent_tasks'>;

/** One part of the stacked bar; `color` null is the unused headroom (the bare track). */
export interface BarSegment {
	key: string;
	label: string;
	value: number;
	color: string | null;
}

export type LaneBalance = 'over' | 'under' | 'even';

/** The GPU lane on its own: the enabled cards (the only ones it lists),
 *  their limits added up, and its summary line. */
export interface GpuLane<T extends LaneCard> {
	cards: T[];
	total: number;
	/** "{enabled} of {cards} cards enabled, {total} encodes at once". */
	summary: string;
}

export interface ConcurrencyLanes {
	gpu: number;
	cpu: number;
	audio: number;
	ceiling: number;
	sum: number;
	headroom: number;
	balance: LaneBalance;
	segments: BarSegment[];
	/** The bar's text alternative. */
	barLabel: string;
}

/** Lane colours, for the bar and each lane's accent: GPU video is the app's
 *  transcoding purple. */
export const LANE_COLORS = {
	gpu: 'var(--color-status-transcoding)',
	cpu: 'var(--color-accent-4)',
	audio: 'var(--color-accent-1)'
} as const;

/** A form value as a lane count: a whole number of 0 or more, else 0 (an
 *  emptied input, or a value the backend will refuse on save). */
export function laneCount(value: unknown): number {
	if (value === null || value === undefined || value === '') return 0;
	const n = Number(value);
	return Number.isInteger(n) && n >= 0 ? n : 0;
}

/** A card limit typed into the GPU lane: a whole number of 1 or more, else
 *  an error the input shows inline (nothing is sent). */
export function cardLimit(raw: string): number {
	const n = Number(raw);
	if (!Number.isInteger(n) || n < 1) throw new Error('Enter a whole number of 1 or more.');
	return n;
}

function plural(n: number, one: string, many: string): string {
	return `${n} ${n === 1 ? one : many}`;
}

export function gpuLane<T extends LaneCard>(gpus: T[]): GpuLane<T> {
	const cards = gpus.filter((g) => g.enabled);
	const total = cards.reduce((sum, g) => sum + g.max_concurrent_tasks, 0);
	return {
		cards,
		total,
		summary: `${cards.length} of ${plural(gpus.length, 'card', 'cards')} enabled, ${plural(total, 'encode', 'encodes')} at once`
	};
}

export function concurrencyLanes(
	gpus: LaneCard[],
	values: { ceiling: unknown; cpu: unknown; audio: unknown }
): ConcurrencyLanes {
	const gpu = gpuLane(gpus).total;
	const cpu = laneCount(values.cpu);
	const audio = laneCount(values.audio);
	const ceiling = laneCount(values.ceiling);
	const sum = gpu + cpu + audio;
	const headroom = Math.max(ceiling - sum, 0);
	let balance: LaneBalance = 'even';
	if (sum > ceiling) balance = 'over';
	else if (sum < ceiling) balance = 'under';
	return {
		gpu,
		cpu,
		audio,
		ceiling,
		sum,
		headroom,
		balance,
		segments: [
			{ key: 'gpu', label: 'GPU video', value: gpu, color: LANE_COLORS.gpu },
			{ key: 'cpu', label: 'CPU video', value: cpu, color: LANE_COLORS.cpu },
			{ key: 'audio', label: 'Audio', value: audio, color: LANE_COLORS.audio },
			{ key: 'unused', label: 'Unused', value: headroom, color: null }
		],
		barLabel: `GPU video ${gpu}, CPU video ${cpu}, audio ${audio}, unused ${headroom}, ceiling ${ceiling}`
	};
}
