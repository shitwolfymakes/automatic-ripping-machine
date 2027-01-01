import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, within } from '$lib/testing/render';
import type { EpisodeStatus } from '$lib/episodes/status';
import EpisodesFact from '../EpisodesFact.svelte';

const status = (state: EpisodeStatus['state'], over: Partial<EpisodeStatus> = {}): EpisodeStatus => ({
	state,
	source: null,
	total: 4,
	unmatched: 0,
	...over
});

const row = () => screen.getByTestId('episode-status');
const text = () => row().textContent?.replace(/\s+/g, ' ').trim();

describe('EpisodesFact', () => {
	afterEach(cleanup);

	it.each([
		['matched', status('matched', { source: 'TVDB' }), 'Episodes matched from TVDB'],
		['guess', status('guess'), 'Review'],
		['attention', status('attention', { unmatched: 2 }), 'Review']
	] as const)('links a %s row to episode matching', async (_state, episodes, name) => {
		const onopen = vi.fn();
		renderComponent(EpisodesFact, { props: { status: episodes, onopen } });
		await fireEvent.click(within(row()).getByRole('button', { name }));
		expect(onopen).toHaveBeenCalledTimes(1);
	});

	it.each([
		['matched', status('matched', { source: 'TVDB' }), 'Episodes matched from TVDB'],
		['matched', status('matched'), 'Episodes matched'],
		['guess', status('guess'), 'Episodes placed, a guess'],
		['attention', status('attention', { unmatched: 2 }), 'Episodes need attention, 2 of 4 titles unmatched'],
		['attention', status('attention', { total: null, unmatched: null }), 'Episodes need attention']
	] as const)('shows a %s row as text where there is no episode matching to open', (_state, episodes, expected) => {
		renderComponent(EpisodesFact, { props: { status: episodes } });
		expect(text()).toBe(expected);
		expect(within(row()).queryByRole('button')).toBeNull();
	});

	it('says what it waits for while matching or without a show', () => {
		renderComponent(EpisodesFact, { props: { status: status('matching', { source: 'TVDB' }) } });
		expect(text()).toContain('Matching episodes...');
		cleanup();
		renderComponent(EpisodesFact, { props: { status: status('waiting') } });
		expect(text()).toBe('Waiting for show');
	});
});
