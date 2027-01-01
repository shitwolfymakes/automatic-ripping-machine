// How the rip reads the disc, as the title tables show it: the whole disc in one pass, or only the ticked titles.
// The backend decides it (`rip_plan` before Start, `rip_invocation` after); nothing here works it out again.
import type { JobView, RipInvocation, RipMethod, RipPlanView, TrackView } from '$lib/types/api.gen';
import type { TitleGroup } from './title-groups';

export type ModeJob = Pick<JobView, 'rip_plan' | 'rip_invocation'>;

/** The invocation Start recorded, else the one it would pick with the ticks as they are; null when neither is known. */
export function ripMode(job: ModeJob): RipInvocation | null {
	return job.rip_invocation ?? job.rip_plan?.invocation ?? null;
}

export function ripsWholeDisc(job: ModeJob): boolean {
	return ripMode(job) === 'mkv_all';
}

const MODE_BADGE: Record<RipInvocation, { text: string; title: string }> = {
	mkv_all: {
		text: 'Full disc',
		title: 'Every title is ripped in one pass. The ticks choose what is transcoded.'
	},
	per_title: { text: 'Single titles', title: 'Only the ticked titles are ripped, one at a time.' }
};

/** The mode badge's text and tooltip, or null when the mode is not known. */
export function modeBadge(job: ModeJob): { text: string; title: string } | null {
	const mode = ripMode(job);
	return mode && MODE_BADGE[mode];
}

/** The rip methods a waiting disc can be set to. */
export const METHOD_OPTIONS: { value: RipMethod; text: string }[] = [
	{ value: 'auto', text: 'Auto' },
	{ value: 'mkv_all', text: 'Full disc' },
	{ value: 'per_title', text: 'Single titles' }
];

/** Shown when a title with no row rules the whole-disc pass out, whatever the method says. */
const FORCED_REASON = 'Full disc is not possible: MakeMKV lists a title that has no row here';

/** Why the mode is what it is: a title with no row forced single titles, the share Auto weighed against its
 *  threshold, or that the method is fixed, by the operator for this disc (`overridden`) or by the settings. */
export function modeReason(plan: RipPlanView, overridden: boolean): string {
	if (plan.forced_per_title) return FORCED_REASON;
	const reason =
		plan.method === 'auto'
			? `Auto: ${plan.ticked_percent}% ticked, full disc from ${plan.full_disc_percent ?? 100}%`
			: null;
	if (overridden) return reason ? `${reason}, set for this disc` : 'set for this disc';
	return reason ?? 'from the settings';
}

/** The tick column's heading: before a whole-disc rip the ticks only choose what is transcoded. `otherwise` is the
 *  table's own heading, which it keeps once the rip has started. */
export function tickHeading(job: ModeJob, otherwise = 'Rip'): string {
	return job.rip_plan?.invocation === 'mkv_all' ? 'Transcode' : otherwise;
}

type ModeGroup = Pick<TitleGroup, 'kept' | 'families' | 'total' | 'ripping'>;

/** Whether a whole-disc rip writes the title: MakeMKV lists it, and it is not under the rip's minimum length. */
function inWholeDiscRip(track: TrackView, minSeconds: number): boolean {
	const seconds = track.duration_seconds ?? track.expected_duration_seconds ?? minSeconds;
	return !track.unrippable && seconds >= minSeconds;
}

/** A group heading's count: "1 of 3 titles rip", and what of them is transcoded when the whole disc is ripped. */
export function groupCountText(group: ModeGroup, job: ModeJob & Partial<Pick<JobView, 'metadata_json'>>): string {
	if (!ripsWholeDisc(job)) return `${group.ripping} of ${group.total} titles rip`;
	const min = job.rip_plan?.min_length_seconds ?? job.metadata_json?.rip_min_length_seconds ?? 0;
	const titles = [...group.kept, ...group.families.flatMap((f) => f.members)];
	const ripped = titles.filter((t) => inWholeDiscRip(t, min)).length;
	return `${ripped} of ${group.total} titles rip, ${group.ripping} to transcode`;
}
