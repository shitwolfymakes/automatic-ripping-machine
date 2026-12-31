// Shared helpers for the system-resource panels (BottomStatsBar + SidebarStats).
import { STAGING_ROOT_KEY } from '$lib/files/files';

/** A CPU or memory bar's tone by percent used. Consumers set it as `data-bar`
 *  on the fill element; `.stats-bar-slot [data-bar]` (BottomStatsBar and
 *  SidebarStats scoped styles) maps it to a token colour. The metric keeps its
 *  own accent until 85 percent, warns from there and is danger from 95. */
export function usageBarColor(pct: number, kind: 'cpu' | 'mem'): 'danger' | 'warning' | 'cpu' | 'mem' {
	if (pct >= 95) return 'danger';
	if (pct >= 85) return 'warning';
	return kind;
}

/** A disk bar's tone by free space, since a nearly full 20 TB array still has
 *  room for many rips: danger under 50 GB free, warning under 250 GB, the disk
 *  accent otherwise (and when the free space is unknown). */
export function storageBarColor(freeGb: number | null): 'danger' | 'warning' | 'disk' {
	if (freeGb === null) return 'disk';
	if (freeGb < 50) return 'danger';
	if (freeGb < 250) return 'warning';
	return 'disk';
}

// Map a /api/system/resources storage root name to the files-browser root key
// (GET /api/files/roots returns MEDIA / RAW / STAGING / ISO / LOG). The resources
// feed names them MEDIA_ROOT / RAW_ROOT / STAGING_ROOT / LOG_DIR, so strip the suffix.
const STORAGE_TO_FILES_ROOT: Record<string, string> = {
	MEDIA_ROOT: 'MEDIA',
	RAW_ROOT: 'RAW',
	STAGING_ROOT: STAGING_ROOT_KEY,
	LOG_DIR: 'LOG',
	ISO_INGRESS_ROOT: 'ISO'
};

// Short names for the storage rows, which name every root on one filesystem.
const STORAGE_ROW_NAMES: Record<string, string> = {
	MEDIA_ROOT: 'Media',
	RAW_ROOT: 'Raw',
	STAGING_ROOT: 'Staging',
	LOG_DIR: 'Logs',
	ISO_INGRESS_ROOT: 'ISO'
};

/** A storage row's label: the short name of every root on its filesystem,
 *  e.g. "Media, Logs". A root with no short name shows its key. */
export function storageRowLabel(names: readonly string[]): string {
	return names.map((n) => STORAGE_ROW_NAMES[n] ?? n).join(', ');
}

/** Deep-link href into the files browser for a storage root, e.g. `/files?root=RAW`.
 *  Falls back to `/files` when the name has no known files-browser root. */
export function filesHref(storageName: string): string {
	const key = STORAGE_TO_FILES_ROOT[storageName];
	return key ? `/files?root=${key}` : '/files';
}
