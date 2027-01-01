import type {
	EpisodeSummary,
	IdentityView,
	JobView,
	MatchPreview,
	PlacedTrackView,
	TrackIdentityView,
	TrackStatus,
	TrackView
} from '$lib/types/api.gen';
import { EXTRA_ROLES, TRACK_ROLE_LABEL, extraRoleLabel, type ExtraRole } from '$lib/jobs/track-roles';
import { holdReasons } from '$lib/episodes/hold';
import {
	activeSource,
	EPISODE_PREFIX,
	isPlacementSource,
	notConfigured,
	sourceLabel,
	standingSources
} from '$lib/episodes/sources';

export type PanelState = 'noseries' | 'matching' | 'unavailable' | 'nomatch' | 'unsure' | 'applied';
/** `guess`: placed by a source whose result was held; shown amber, never auto-started. `source` is the claim
 * source that placed the row (any source, the disc map included); null when set by hand or unplaced. */
export type Origin = { kind: 'auto' | 'guess' | 'you' | 'none'; source: string | null };
/** The track fields a placement sets; Revert puts them back. */
export const PLACEMENT_FIELDS = ['role', 'season', 'episode_number', 'episode_number_end', 'episode_name'] as const;
export interface EpisodeRow {
	trackId: string;
	ref: string;
	length: string;
	code: string;
	name: string;
	origin: Origin;
	/** The placing source's confidence in this track; null when it gave none. */
	confidence: number | null;
	/** Why the placing source's result was held, for a guess; null otherwise. */
	holdReason: string | null;
	/** In a preview, the placement its apply leaves on the track, whichever source places it then. `matched` says
	 * the previewed source itself places the track, with `confidence` its score for it. Null outside a preview. */
	proposed: { code: string; name: string; confidence: number | null; matched: boolean } | null;
	/** Applying the preview changes the placement, and the row is not set by hand. */
	changed: boolean;
	/** The placement was set by hand. */
	handSet: boolean;
	/** The output name was set by hand. */
	nameSet: boolean;
	/** The track's own output name; null when the template names it. */
	customName: string | null;
	/** The placing source suggests leaving this included track out. */
	skip: boolean;
	/** The refs of the other rows placed on the same episode, joined; null when none. */
	duplicateOf: string | null;
	/** The track's saved season; null when none is set (never assumed). */
	season: number | null;
	/** The episode the track is placed on (the first of a span); null when it holds none. */
	episode: number | null;
	/** The title's length as the ripper reads it: the scan's estimate before a measured length. */
	seconds: number | null;
	/** Left out of the transcode output. */
	excluded: boolean;
	/** The track's rip status; a skipped one was never ripped. */
	status: TrackStatus;
	/** MakeMKV did not list the title, so no rip reads it and it can never be included; skipped at rip-start. */
	unrippable: boolean;
	/** Rip attempts so far; a new attempt starts the live rip percent over. */
	attempts: number;
	/** The picker option that is this row's current placement ('' when none): a
	 * role value, or the episode's `placementValue`. */
	pickValue: string;
}

const RAN = new Set(['ok', 'miss', 'skipped', 'error']);

const pad = (n: number) => String(n).padStart(2, '0');

function episodeCode(
	season: number | null | undefined,
	ep: number | null | undefined,
	end?: number | null
): string | null {
	if (ep == null) return null;
	const span = end != null && end !== ep ? `-E${pad(end)}` : '';
	// A seasonless episode shows no season rather than an assumed one.
	return `S${season == null ? '-' : pad(season)}E${pad(ep)}${span}`;
}

export function formatLength(seconds: number | null | undefined): string {
	if (seconds == null) return '-';
	const m = Math.floor(seconds / 60);
	return `${m}:${pad(seconds % 60)}`;
}

export function failedSources(identity: IdentityView): { id: string; label: string; detail: string | null }[] {
	return Object.entries(identity.sources ?? {})
		.filter(([id, s]) => isPlacementSource(id) && s?.status === 'error')
		.map(([id, s]) => ({ id, label: sourceLabel(id), detail: s?.detail ?? null }));
}

export function panelState(job: JobView, identity: IdentityView | null, matching: boolean): PanelState {
	if (!job.has_series) return 'noseries';
	if (matching) return 'matching';
	const sources = identity?.sources ?? {};
	const ran = Object.entries(sources).filter(([id, s]) => isPlacementSource(id) && RAN.has(s?.status ?? 'ok'));
	if (!identity) return 'unavailable';
	const placedBy = standingSources(identity).length > 0;
	// Every episode source skipped as not configured, and nothing else placed
	// the tracks: nothing can ever place them. No episode source at all
	// (cleared, or not yet run) is a plain no match, so the source switcher is at hand.
	const episodeRan = ran.filter(([id]) => id.startsWith(EPISODE_PREFIX)).map(([, s]) => s);
	if (!placedBy && episodeRan.length > 0 && episodeRan.every((s) => notConfigured(s))) return 'unavailable';
	if (!placedBy) return 'nomatch';
	// The resolver's own word: the winning placement came from a held result.
	if (job.episodes_unsure) return 'unsure';
	return 'applied';
}

const MANUAL = 'manual';

/** Who placed a track: you when any placement field is set by hand, else the source the episode (or role) came
 * from, whatever it is. */
function origin(t: TrackIdentityView, identity: IdentityView, unsure: boolean): Origin {
	const prov = t.identity_provenance ?? {};
	if (PLACEMENT_FIELDS.some((f) => prov[f] === MANUAL)) return { kind: 'you', source: null };
	const src = prov.episode_number ?? prov.role ?? null;
	if (!src) return { kind: 'none', source: null };
	// The job's own flag decides: a source may be held while the job was resolved sure.
	return { kind: unsure && identity.sources?.[src]?.suggestion ? 'guess' : 'auto', source: src };
}

/** A row's placed episode span by season; null when it holds no episode. */
function span(t: TrackIdentityView | undefined): { season: number | null; from: number; to: number } | null {
	if (t?.episode_number == null || extraRoleLabel(t.role)) return null;
	return { season: t.season ?? null, from: t.episode_number, to: t.episode_number_end ?? t.episode_number };
}

/** For each track, the refs of the other tracks placed on an episode it also holds (same season, overlapping
 * span). */
function duplicates(tracks: TrackView[], byTrack: Map<string, TrackIdentityView>): Map<string, string[]> {
	const spans = tracks.map((tr) => ({ tr, s: span(byTrack.get(tr.id)) }));
	const found = new Map<string, string[]>();
	for (const a of spans) {
		for (const b of spans) {
			if (a === b || !a.s || !b.s || a.s.season !== b.s.season) continue;
			if (a.s.from <= b.s.to && b.s.from <= a.s.to)
				found.set(a.tr.id, [...(found.get(a.tr.id) ?? []), b.tr.source_ref]);
		}
	}
	return found;
}

/** How a placement reads: an extra by its role's label, an episode by its code and name, else Not placed. */
function shown(placed: PlacedTrackView | undefined): { code: string; name: string } {
	const extra = extraRoleLabel(placed?.role);
	if (extra) return { code: extra, name: '' };
	const code = episodeCode(placed?.season, placed?.episode_number, placed?.episode_number_end);
	return { code: code ?? 'Not placed', name: placed?.episode_name ?? '' };
}

/** What applying the preview leaves on a track, with the previewed source's own match of it when it has one. */
function proposedFor(preview: MatchPreview | null, track: TrackView): EpisodeRow['proposed'] {
	const after = preview?.placements?.[track.id];
	if (!after) return null;
	const match = preview?.outcomes?.[0]?.matches?.find((m) => m.source_ref === track.source_ref);
	return { ...shown(after), confidence: match?.confidence ?? null, matched: match !== undefined };
}

export function buildRows(
	tracks: TrackView[],
	identity: IdentityView,
	preview: MatchPreview | null,
	unsure = false
): EpisodeRow[] {
	const byTrack = new Map((identity.tracks ?? []).map((t) => [t.track_id, t]));
	const active = activeSource(identity);
	const repeats = duplicates(tracks, byTrack);
	return tracks.map((track) => {
		const t = byTrack.get(track.id);
		const o: Origin = t ? origin(t, identity, unsure) : { kind: 'none', source: null };
		const placing = o.source ?? active;
		const proposal = t && placing ? t.proposals?.[placing] : undefined;
		const excluded = track.excluded ?? false;
		const role = t?.role ?? null;
		const { code: current, name } = shown(t);
		const proposed = proposedFor(preview, track);
		const handSet = o.kind === 'you';
		let pickValue = '';
		if (role && extraRoleLabel(role)) pickValue = role;
		else if (t?.episode_number != null) pickValue = placementValue(t.season, t.episode_number);
		return {
			trackId: track.id,
			ref: track.source_ref,
			length: formatLength(track.expected_duration_seconds ?? track.duration_seconds),
			code: current,
			name,
			origin: o,
			confidence: proposal?.confidence ?? null,
			holdReason: o.kind === 'guess' ? holdReasons(identity, o.source).join(' ') || null : null,
			proposed,
			changed: !handSet && proposed !== null && proposed.code !== current,
			handSet,
			nameSet: t?.identity_provenance?.custom_filename === MANUAL,
			customName: t?.custom_filename ?? null,
			skip: !excluded && proposal?.selected === false,
			duplicateOf: repeats.get(track.id)?.join(', ') ?? null,
			season: t?.season ?? track.season ?? null,
			episode: span(t)?.from ?? null,
			seconds: track.expected_duration_seconds ?? track.duration_seconds ?? null,
			excluded,
			status: track.status,
			unrippable: track.unrippable === true,
			attempts: track.attempts,
			pickValue
		};
	});
}

/** A row's placement mark, shown only where the value is not the header source's own: "you" for a hand-set
 * placement, "guess" with the confidence for an unsure match (the hold reason as its title), or the name of
 * another source that placed it. Exact matches and hand-set values carry no number. */
export interface PlacementMark {
	text: string;
	tone: 'you' | 'warning' | 'info';
	title: string | null;
}

export function placementMark(row: EpisodeRow, headerSource: string | null): PlacementMark | null {
	const { kind, source } = row.origin;
	if (kind === 'you') return { text: 'you', tone: 'you', title: null };
	if (kind === 'guess') {
		const text = row.confidence == null ? 'guess' : `guess ${row.confidence.toFixed(2)}`;
		return { text, tone: 'warning', title: row.holdReason };
	}
	if (kind === 'auto' && source && source !== headerSource)
		return { text: sourceLabel(source), tone: 'info', title: null };
	return null;
}

/** A row's cell under "<Source> proposes" in a preview: kept when set by hand, the placement the apply leaves
 * when that changes it, "same" when the source places the row where it is (or nothing places it), or not placed
 * by the source while another source keeps it as it is. */
export type ProposalCell =
	| { kind: 'kept' }
	| { kind: 'changed'; code: string; name: string; confidence: number | null }
	| { kind: 'same'; confidence: number | null }
	| { kind: 'unplaced'; text: string };

export function proposalCell(row: EpisodeRow, label: string): ProposalCell {
	if (row.handSet) return { kind: 'kept' };
	const p = row.proposed;
	if (p && row.changed) return { kind: 'changed', code: p.code, name: p.name, confidence: p.confidence };
	if (p?.matched || row.code === 'Not placed') return { kind: 'same', confidence: p?.confidence ?? null };
	const keeper = row.origin.source ? `, ${sourceLabel(row.origin.source)} keeps it` : '';
	return { kind: 'unplaced', text: `not placed by ${label}${keeper}` };
}

/** The picker value of a saved episode placement: `s<season>e<episode>` as
 * `pickerOptions` values them, or `e<episode>` for a seasonless one, which
 * `parseHandPick` never reads as season 0. */
export function placementValue(season: number | null | undefined, episode: number): string {
	return season == null ? `e${episode}` : `s${season}e${episode}`;
}

export const ROLE_OPTIONS = EXTRA_ROLES.map((value) => ({ value, label: TRACK_ROLE_LABEL[value] }));

/** The episode numbers the other tracks of a season already hold, a
 * two-part episode's whole span included: `pickerOptions` marks them
 * used. */
export function usedEpisodeNumbers(tracks: Iterable<TrackIdentityView>, season: number, trackId: string): Set<number> {
	const used = new Set<number>();
	for (const t of tracks) {
		if (t.track_id === trackId || t.season !== season || t.episode_number == null) continue;
		for (let n = t.episode_number; n <= (t.episode_number_end ?? t.episode_number); n++) used.add(n);
	}
	return used;
}

/** The by-hand choices for one track in one season: its episodes by number, the specials (valued as season 0)
 * after them, an episode another track already holds marked used where it falls, then the roles. */
export function pickerOptions(
	episodes: EpisodeSummary[],
	season: number,
	used: Set<number>
): { value: string; label: string }[] {
	const items = episodes.map((e) => {
		const special = !!e.special || season === 0;
		// A special in a regular season's list is numbered in season 0, so the
		// season's used numbers do not apply to it.
		const isUsed = (season === 0 || !e.special) && used.has(e.number);
		const code = special ? `S00E${pad(e.number)}` : `E${pad(e.number)}`;
		const parts = [[code, e.name].filter(Boolean).join(' ')];
		if (e.runtime_s != null) parts.push(`${Math.round(e.runtime_s / 60)}m`);
		if (special) parts.push('special');
		const label = parts.join(', ') + (isUsed ? ' (used)' : '');
		return { e, special, value: `s${special ? 0 : season}e${e.number}`, label };
	});
	items.sort((a, b) => +a.special - +b.special || a.e.number - b.e.number);
	return [...items.map(({ value, label }) => ({ value, label })), ...ROLE_OPTIONS];
}

/** The episode an unplaced row most likely holds: the first of the season's episodes no other track holds after
 *  the closest title before it on the disc placed in the same season, else the season's first free one; null when
 *  all are held. `rows` are in disc order; specials are never suggested. */
export function nextInLine(
	rows: readonly Pick<EpisodeRow, 'trackId' | 'pickValue'>[],
	trackId: string,
	season: number,
	episodes: readonly EpisodeSummary[],
	used: ReadonlySet<number>
): number | null {
	const free = episodes
		.filter((e) => (season === 0 || !e.special) && !used.has(e.number))
		.map((e) => e.number)
		.sort((a, b) => a - b);
	const above = rows
		.slice(
			0,
			Math.max(
				0,
				rows.findIndex((r) => r.trackId === trackId)
			)
		)
		.reverse();
	const after = above.map((r) => parseHandPick(r.pickValue)).find((p) => p && 'season' in p && p.season === season);
	const from = after && 'episode' in after ? after.episode : 0;
	return free.find((n) => n > from) ?? free[0] ?? null;
}

/** A picker value read back: a role, or an episode by its season and
 * number. */
type HandPick = { role: ExtraRole } | { season: number; episode: number };

/** Reads a value `pickerOptions` gave back; null for any other value. */
export function parseHandPick(value: string): HandPick | null {
	const role = EXTRA_ROLES.find((r) => r === value);
	if (role) return { role };
	const m = /^s(\d+)e(\d+)$/.exec(value);
	if (!m) return null;
	return { season: Number(m[1]), episode: Number(m[2]) };
}

/** The name of the picked episode in its season's list, or null when
 * the list does not hold it. A pick in season 0 matches a special (or
 * any episode of a season 0 list), and only those. */
export function pickedEpisodeName(
	list: EpisodeSummary[],
	listSeason: number | null,
	season: number,
	episode: number
): string | null {
	return list.find((e) => e.number === episode && (!!e.special || listSeason === 0) === (season === 0))?.name ?? null;
}

/** Rows with a placement on the track: an episode (sure or a guess) or a
 * non-episode role, the same rule the Home card's Episodes row uses. */
export function placedCount(rows: EpisodeRow[]): number {
	return rows.filter((r) => r.code !== 'Not placed').length;
}
