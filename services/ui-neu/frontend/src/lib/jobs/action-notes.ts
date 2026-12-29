// Wording of the transient note the job page flashes after an identify
// (resolve) or an apply-session lands. Pure: the page decides when to flash.
import type { ApplySessionResponse, ResolveResponse } from '$lib/types/api.gen';
import { plural } from '$lib/utils/plural';

// "N sessions queued" when the resolve fanned out to any sessions, then ", N held"
// when some stay parked (their notes on the job say why) and ", N wait for the rip"
// for those parked until the rip finishes; else null.
export function identifyNote(resp: ResolveResponse): string | null {
	if (!resp.fan_out?.length) return null;
	const queued = resp.fan_out.filter((o) => o.status === 'queued').length;
	const waits = resp.fan_out.filter((o) => o.status !== 'queued' && o.skipped_reason === 'no_tracks').length;
	const held = resp.fan_out.length - queued - waits;
	const parts = [`${queued} ${plural(queued, 'session')} queued`];
	if (held) parts.push(`${held} held`);
	if (waits) parts.push(`${waits} ${plural(waits, 'waits', 'wait')} for the rip`);
	return parts.join(', ');
}

export function applyNote(resp: ApplySessionResponse, postRip: boolean): string {
	if (resp.session_application?.status === 'waiting_identify') {
		// Pre-rip applies park until rip-complete. A post-rip park (identity
		// still pending, or no title resolved an output) has no such
		// promise, so just say waiting.
		return postRip ? 'Session parked; waiting' : 'Session parked; applies when the rip finishes';
	}
	const n = resp.tasks?.length ?? 0;
	return `${n} transcode ${plural(n, 'task')} queued`;
}
