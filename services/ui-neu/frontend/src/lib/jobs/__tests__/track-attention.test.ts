import { describe, expect, it } from 'vitest';
import { needsAttention } from '../track-attention';
import type { TrackStageView, TrackView } from '$lib/types/api.gen';

const stage = (status: TrackStageView['status']): TrackStageView => ({
	status,
	bytes_durable: 0,
	source_size: null,
	linked: null,
	attempts: 0,
	last_error: null,
	staged_at: null
});

const track = (over: Partial<TrackView>) => ({ status: 'queued', ...over }) as TrackView;

describe('needsAttention', () => {
	it.each([
		['its rip is running', { status: 'in_progress' }],
		['its rip failed', { status: 'failed' }],
		['its rip can still be cancelled', { can_cancel_rip: true }],
		['its staging copy is waiting', { status: 'done', stage: stage('pending') }],
		['its staging copy failed', { status: 'done', stage: stage('failed') }],
		['its transcode is running', { status: 'done', transcode_status: 'in_progress' }],
		['its transcode failed', { status: 'done', transcode_status: 'failed' }]
	] as [string, Partial<TrackView>][])('holds when %s', (_name, over) => {
		expect(needsAttention(track(over))).toBe(true);
	});

	it.each([
		['is waiting for its rip', { status: 'queued' }],
		['was skipped', { status: 'skipped' }],
		['ripped and has nothing else to show', { status: 'done', stage: null, transcode_status: null }],
		['ripped and is staged', { status: 'done', stage: stage('staged') }],
		['ripped and waits for its transcode', { status: 'done', transcode_status: 'queued' }],
		['finished its transcode', { status: 'done', transcode_status: 'done' }],
		['cannot be cancelled', { status: 'done', can_cancel_rip: false }]
	] as [string, Partial<TrackView>][])('does not hold for a title that %s', (_name, over) => {
		expect(needsAttention(track(over))).toBe(false);
	});
});
