import type { IdentityView, MatchOutcomeView, MatchPreview, PlacedTrackView } from '$lib/types/api.gen';

/** A preview of `outcomes` over `identity` whose apply puts each match of the first outcome on its track and
 * leaves every other track as it is. A test of an apply that does anything else writes `placements` out. */
export function previewOver(identity: IdentityView, outcomes: MatchOutcomeView[]): MatchPreview {
	const matches = new Map((outcomes[0]?.matches ?? []).map((m) => [m.source_ref, m]));
	const placements: Record<string, PlacedTrackView> = {};
	for (const t of identity.tracks ?? []) {
		const m = matches.get(t.source_ref);
		placements[t.track_id] = m
			? {
					role: 'episode',
					season: m.season,
					episode_number: m.episode,
					episode_number_end: m.episode_end,
					episode_name: m.episode_name
				}
			: {
					role: t.role,
					season: t.season,
					episode_number: t.episode_number,
					episode_number_end: t.episode_number_end,
					episode_name: t.episode_name
				};
	}
	return { outcomes, placements };
}
