// Site storage that copes with a browser blocking it or running out of room.
// When a write throws (site data blocked, a locked-down browser, the quota
// full), the value is kept in memory instead, so it lasts for this page load,
// and reads look in memory first so it wins over any older stored copy.
// Each helper works on localStorage unless told to use sessionStorage.

/** Which Web Storage area to use. */
export type StorageArea = 'local' | 'session';

const memory: Record<StorageArea, Map<string, string>> = { local: new Map(), session: new Map() };

// Resolved inside each try: reading window.localStorage itself throws when site data is blocked.
function storage(area: StorageArea): Storage {
	return area === 'session' ? sessionStorage : localStorage;
}

/** The stored value, or null when there is none. */
export function readStorage(key: string, area: StorageArea = 'local'): string | null {
	const kept = memory[area].get(key);
	if (kept !== undefined) return kept;
	try {
		return storage(area).getItem(key);
	} catch {
		return null;
	}
}

/** Stores the value. */
export function writeStorage(key: string, value: string, area: StorageArea = 'local'): void {
	try {
		storage(area).setItem(key, value);
		memory[area].delete(key);
	} catch {
		memory[area].set(key, value);
		dropStored(key, area);
	}
}

/** Removes the stored copy after a failed write, so a reload cannot bring the older value back. */
function dropStored(key: string, area: StorageArea): void {
	try {
		storage(area).removeItem(key);
	} catch {
		/* storage unavailable: there is no stored copy to bring back */
	}
}

/** Removes the value. */
export function removeStorage(key: string, area: StorageArea = 'local'): void {
	memory[area].delete(key);
	try {
		storage(area).removeItem(key);
	} catch {
		/* storage unavailable: the in-memory copy is already gone */
	}
}
