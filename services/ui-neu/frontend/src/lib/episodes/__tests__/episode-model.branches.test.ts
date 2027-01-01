import { describe, it, expect } from 'vitest';
import { failedSources, panelState, buildRows } from '../episode-model';
import type { IdentityView, JobView, MatchPreview, TrackView } from '$lib/types/api.gen';

const job = (o: Partial<JobView> = {}) => ({ has_series: true, media_type: 'tv', ...o }) as JobView;
const ident = (o: Record<string, unknown> = {}) => ({ pin: {}, ...o }) as unknown as IdentityView;
const track = (o: Partial<TrackView> = {}) => ({ id: 'trk_0', source_ref: 't00', ...o }) as TrackView;
const preview = (placed: Record<string, unknown>) => ({ outcomes: [], placements: { trk_0: placed } }) as MatchPreview;

describe('failedSources', () => {
	it('an identity with no sources has none failed', () => {
		expect(failedSources(ident())).toEqual([]);
	});
	it('an error source the provider list does not have is labelled by its provider id', () => {
		const id = ident({ sources: { 'placement:episode_runtime:other': { status: 'error', detail: 'boom' } } });
		expect(failedSources(id)).toEqual([{ id: 'placement:episode_runtime:other', label: 'other', detail: 'boom' }]);
	});
	it('an error source with no detail has a null detail', () => {
		const id = ident({ sources: { 'placement:episode_runtime:tmdb': { status: 'error' } } });
		expect(failedSources(id)).toEqual([{ id: 'placement:episode_runtime:tmdb', label: 'TMDb', detail: null }]);
	});
});

describe('panelState', () => {
	it('an episode source with no status counts as ok', () => {
		expect(panelState(job(), ident({ sources: { 'placement:episode_runtime:tmdb': {} } }), false)).toBe('applied');
	});
});

describe('buildRows', () => {
	it('a track with no identity provenance has origin none', () => {
		const id = ident({ tracks: [{ track_id: 'trk_0', source_ref: 't00' }] });
		expect(buildRows([track()], id, null)[0].origin).toEqual({ kind: 'none', source: null });
	});
	it('a preview that leaves a track with nothing set proposes Not placed with an empty name and no score', () => {
		const rows = buildRows([track()], ident(), preview({}));
		expect(rows[0].proposed).toEqual({ code: 'Not placed', name: '', confidence: null, matched: false });
	});
	it('a preview with no outcome still proposes what its apply leaves', () => {
		const rows = buildRows([track()], ident(), { placements: { trk_0: { season: 2, episode_number: 3 } } });
		expect(rows[0].proposed).toEqual({ code: 'S02E03', name: '', confidence: null, matched: false });
	});
	it("an outcome with no matches leaves the row's proposal unmatched", () => {
		const bare = { outcomes: [{ source_id: 'x' }], placements: { trk_0: {} } } as MatchPreview;
		expect(buildRows([track()], ident(), bare)[0].proposed?.matched).toBe(false);
	});
	it('with no duration the track length falls back to the expected duration', () => {
		const rows = buildRows([track({ expected_duration_seconds: 125 })], ident(), null);
		expect(rows[0]).toMatchObject({ length: '2:05', seconds: 125 });
	});
	it('with neither duration the length is a dash and the seconds are null', () => {
		const rows = buildRows([track()], ident(), null);
		expect(rows[0]).toMatchObject({ length: '-', seconds: null });
	});
});
