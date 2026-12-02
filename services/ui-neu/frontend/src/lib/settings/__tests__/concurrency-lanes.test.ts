import { describe, it, expect } from 'vitest';
import { cardLimit, concurrencyLanes, gpuLane, laneCount, LANE_COLORS } from '../concurrency-lanes';

const card = (id: string, enabled: boolean, max_concurrent_tasks: number) => ({ id, enabled, max_concurrent_tasks });

describe('laneCount', () => {
	it('keeps a whole number of 0 or more', () => {
		expect(laneCount(4)).toBe(4);
		expect(laneCount(0)).toBe(0);
		expect(laneCount('3')).toBe(3);
	});

	it('reads an emptied, negative, fractional or non-numeric value as 0', () => {
		expect(laneCount(null)).toBe(0);
		expect(laneCount(undefined)).toBe(0);
		expect(laneCount('')).toBe(0);
		expect(laneCount(-2)).toBe(0);
		expect(laneCount(1.5)).toBe(0);
		expect(laneCount('abc')).toBe(0);
	});
});

describe('cardLimit', () => {
	it('reads a whole number of 1 or more', () => {
		expect(cardLimit('3')).toBe(3);
		expect(cardLimit('1')).toBe(1);
	});

	it.each(['0', '-1', '1.5', '', 'two'])('refuses %j', (raw) => {
		expect(() => cardLimit(raw)).toThrow('Enter a whole number of 1 or more.');
	});
});

const gpus = [card('a', true, 2), card('b', true, 2), card('c', false, 5)];

describe('gpuLane', () => {
	it('lists and counts only the enabled cards', () => {
		const lane = gpuLane(gpus);
		expect(lane.cards.map((g) => g.id)).toEqual(['a', 'b']);
		expect(lane.total).toBe(4);
		expect(lane.summary).toBe('2 of 3 cards enabled, 4 encodes at once');
	});

	it('words one card and one encode in the singular', () => {
		expect(gpuLane([card('a', true, 1)]).summary).toBe('1 of 1 card enabled, 1 encode at once');
	});

	it('words a list with no cards', () => {
		expect(gpuLane([]).summary).toBe('0 of 0 cards enabled, 0 encodes at once');
	});
});

describe('concurrencyLanes', () => {
	it('counts only the enabled cards: a disabled card is in no total', () => {
		const lanes = concurrencyLanes(gpus, { ceiling: 16, cpu: 2, audio: 8 });
		expect(lanes.gpu).toBe(4);
		expect(lanes.sum).toBe(14);
		expect(lanes.barLabel).toBe('GPU video 4, CPU video 2, audio 8, unused 2, ceiling 16');
	});

	it('is under when the lanes add up to less than the ceiling, with the gap as headroom', () => {
		const lanes = concurrencyLanes(gpus, { ceiling: 16, cpu: 2, audio: 8 });
		expect(lanes.balance).toBe('under');
		expect(lanes.headroom).toBe(2);
		expect(lanes.ceiling).toBe(16);
	});

	it('is over when the lanes add up to more than the ceiling, with no headroom', () => {
		const lanes = concurrencyLanes(gpus, { ceiling: 10, cpu: 2, audio: 8 });
		expect(lanes.balance).toBe('over');
		expect(lanes.headroom).toBe(0);
	});

	it('is even when the lanes add up to the ceiling', () => {
		const lanes = concurrencyLanes(gpus, { ceiling: 14, cpu: 2, audio: 8 });
		expect(lanes.balance).toBe('even');
		expect(lanes.headroom).toBe(0);
	});

	it('gives the bar a segment per lane plus the unused headroom, GPU video in the transcoding purple', () => {
		const { segments } = concurrencyLanes(gpus, { ceiling: 16, cpu: 2, audio: 8 });
		expect(segments).toEqual([
			{ key: 'gpu', label: 'GPU video', value: 4, color: 'var(--color-status-transcoding)' },
			{ key: 'cpu', label: 'CPU video', value: 2, color: LANE_COLORS.cpu },
			{ key: 'audio', label: 'Audio', value: 8, color: LANE_COLORS.audio },
			{ key: 'unused', label: 'Unused', value: 2, color: null }
		]);
		expect(LANE_COLORS.gpu).toBe('var(--color-status-transcoding)');
	});

	it('reads unset form values as 0', () => {
		const lanes = concurrencyLanes([], { ceiling: '', cpu: null, audio: undefined });
		expect(lanes).toMatchObject({ gpu: 0, cpu: 0, audio: 0, ceiling: 0, sum: 0, headroom: 0, balance: 'even' });
	});
});
