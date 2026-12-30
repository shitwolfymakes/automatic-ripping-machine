// The settings link under a refused ISO rip: only the rip limit has a setting to change.
import { ApiError } from '$lib/api/client';
import type { ActionLink } from '$lib/stores/toast.svelte';

/** The backend's words for a refused rip over the limit (`create_iso_rip` in arm_backend/iso_rips.py). */
const LIMIT_REACHED = 'The ISO rip limit is reached';

/** Where the refusal's setting is changed: the rip limit's field in Settings > Ripping; null for any other error. */
export function isoStartErrorLink(e: unknown): ActionLink | null {
	if (!(e instanceof ApiError) || e.status !== 409 || !e.message.startsWith(LIMIT_REACHED)) return null;
	return { href: '/settings#Ripping/max_parallel_iso_rips', label: 'Change the limit in Settings' };
}
