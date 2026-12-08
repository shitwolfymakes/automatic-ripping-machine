import type { StorageRoot } from '$lib/types/api.gen';
import { sharesRawDisk } from '$lib/dashboard/system-health';

// Shared helpers for the system-resource panels (BottomStatsBar + SidebarStats).

/** Usage-bar tone by percent + metric kind. Consumers set this as
 *  `data-bar` on the fill element; `.stats-bar-slot [data-bar]` (BottomStatsBar
 *  and SidebarStats scoped styles) maps it to a token colour - danger/warning
 *  override the metric's own accent once usage gets high. */
export function barColor(pct: number, kind: 'cpu' | 'mem' | 'disk'): 'danger' | 'warning' | 'cpu' | 'mem' | 'disk' {
	if (pct >= 90) return 'danger';
	if (pct >= 70) return 'warning';
	return kind;
}

// Map a /api/system/resources storage root name to the files-browser root key
// (GET /api/files/roots returns MEDIA / RAW / STAGING / ISO / LOG). The resources
// feed names them MEDIA_ROOT / RAW_ROOT / STAGING_ROOT / LOG_DIR, so strip the suffix.
const STORAGE_TO_FILES_ROOT: Record<string, string> = {
	MEDIA_ROOT: 'MEDIA',
	RAW_ROOT: 'RAW',
	STAGING_ROOT: 'STAGING',
	LOG_DIR: 'LOG',
	ISO_INGRESS_ROOT: 'ISO'
};

// Short names for the storage rows, which name every root on one filesystem.
const STORAGE_ROW_NAMES: Record<string, string> = {
	MEDIA_ROOT: 'Media',
	RAW_ROOT: 'Raw',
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
