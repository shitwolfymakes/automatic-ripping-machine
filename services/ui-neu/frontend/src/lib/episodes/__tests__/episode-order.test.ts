import { describe, it, expect } from 'vitest';
import { inEpisodeOrder, type EpisodePlace } from '../episode-order';

const at = (id: string, season: number | null, episode: number | null) => ({ id, season, episode });
const order = (items: (EpisodePlace & { id: string })[]) => inEpisodeOrder(items, (i) => i).map((i) => i.id);

describe('inEpisodeOrder', () => {
	it('sorts by season, then episode', () => {
		expect(order([at('s2e1', 2, 1), at('s1e10', 1, 10), at('s1e2', 1, 2)])).toEqual(['s1e2', 's1e10', 's2e1']);
	});

	it('puts titles with no episode last, in the order given', () => {
		expect(order([at('b', null, null), at('e2', 1, 2), at('a', 1, null), at('e1', 1, 1)])).toEqual([
			'e1',
			'e2',
			'b',
			'a'
		]);
	});

	it('puts an episode with no season after those that have one', () => {
		expect(order([at('none', null, 1), at('s3e9', 3, 9)])).toEqual(['s3e9', 'none']);
	});

	it('keeps the given order for the same episode and leaves the input alone', () => {
		const items = [at('first', 1, 1), at('second', 1, 1), at('zero', 1, 0)];
		expect(order(items)).toEqual(['zero', 'first', 'second']);
		expect(items.map((i) => i.id)).toEqual(['first', 'second', 'zero']);
	});
});
