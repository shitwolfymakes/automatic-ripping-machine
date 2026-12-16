// What a job's tracks will be named: the session's naming preview split into
// the folder every output shares and each track's own name inside it.
import type { JobNamingPreviewResponse } from '$lib/types/api.gen';

/** One track's output name. `prefix` is any folder between the shared folder and the file ("Extras/"), `stem`
 * the file name without its extension: the part an output name set by hand replaces. */
export interface OutputName {
	prefix: string;
	stem: string;
	path: string;
}

export interface OutputNames {
	/** The session the names come from; null when the preview does not name one. */
	session: string | null;
	/** The folder every output shares, ending in "/"; '' when they share none. */
	folder: string;
	/** By track id; a track left out of the transcode has none. */
	names: Map<string, OutputName>;
}

const dirOf = (path: string) => path.slice(0, path.lastIndexOf('/') + 1);

/** The longest folder (ending in "/") that every path is in. */
function sharedFolder(paths: string[]): string {
	if (paths.length === 0) return '';
	let shared = dirOf(paths[0]);
	for (const p of paths.slice(1)) {
		while (shared && !p.startsWith(shared)) shared = dirOf(shared.slice(0, -1));
	}
	return shared;
}

function stemOf(file: string): string {
	const dot = file.lastIndexOf('.');
	return dot > 0 ? file.slice(0, dot) : file;
}

/** The preview's names, relative to the folder they share; null when no session is routed to the job. */
export function outputNames(preview: JobNamingPreviewResponse): OutputNames | null {
	if (!preview.routed) return null;
	const items = preview.items ?? [];
	const folder = sharedFolder(items.map((i) => i.output_path));
	const names = new Map<string, OutputName>();
	for (const i of items) {
		const rest = i.output_path.slice(folder.length);
		const dir = dirOf(rest);
		names.set(i.track_id, { prefix: dir, stem: stemOf(rest.slice(dir.length)), path: i.output_path });
	}
	return { session: preview.session_name ?? null, folder, names };
}

/** A folder split after each "/", so it can wrap only there. */
export function folderSegments(folder: string): string[] {
	return folder.match(/[^/]*\//g) ?? (folder ? [folder] : []);
}
