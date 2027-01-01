// Hash addresses for a session or a preset in Settings > Sessions. Opening one
// lands on the Sessions tab with that item's builder or sidebar open
// (parsed by `sessionsTargetFromHash` in tabs.ts).

export type SessionsTargetKind = 'session' | 'rip-preset' | 'transcode-preset';

function sessionsHref(kind: SessionsTargetKind, id: string): string {
	return `/settings#sessions/${kind}=${encodeURIComponent(id)}`;
}

export const sessionHref = (id: string): string => sessionsHref('session', id);
export const ripPresetHref = (id: string): string => sessionsHref('rip-preset', id);
export const transcodePresetHref = (id: string): string => sessionsHref('transcode-preset', id);
