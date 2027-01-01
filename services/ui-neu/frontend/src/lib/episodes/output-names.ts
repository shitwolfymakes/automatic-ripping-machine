// What a job's tracks will be named: the session's naming preview split into
// the folder every output shares and each track's own name inside it.
import type { JobNamingPreviewResponse } from '$lib/types/api.gen';
import { pathBasename, pathDirname, pathExtension, pathStem } from '$lib/utils/path';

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

/** The file name to save for `text` typed over a track's output name (`name`; undefined when the preview has
 * none): the trimmed text with the name's extension put back. The server reads what follows the last dot of a
 * saved name as its extension, so "Mr. Robot - s01e01" sent bare would be filed as "Mr". Blank text stays blank,
 * text that already ends in the extension is left alone, and with no previewed name there is none to add. */
export function typedFileName(text: string, name: OutputName | undefined): string {
	const typed = text.trim();
	const ext = name ? pathExtension(pathBasename(name.path)) : '';
	return !typed || typed.toLowerCase().endsWith(ext.toLowerCase()) ? typed : typed + ext;
}

/** The longest folder (ending in "/") that every path is in. */
function sharedFolder(paths: string[]): string {
	if (paths.length === 0) return '';
	let shared = pathDirname(paths[0]);
	for (const p of paths.slice(1)) {
		while (shared && !p.startsWith(shared)) shared = pathDirname(shared.slice(0, -1));
	}
	return shared;
}

/** Output paths by track id, relative to the folder they share. */
export function namesOf(paths: Record<string, string>, session: string | null = null): OutputNames {
	const folder = sharedFolder(Object.values(paths));
	const names = new Map<string, OutputName>();
	for (const [trackId, path] of Object.entries(paths)) {
		const rest = path.slice(folder.length);
		const dir = pathDirname(rest);
		names.set(trackId, { prefix: dir, stem: pathStem(rest.slice(dir.length)), path });
	}
	return { session, folder, names };
}

/** The preview's names, relative to the folder they share; null when no session is routed to the job. */
export function outputNames(preview: JobNamingPreviewResponse): OutputNames | null {
	if (!preview.routed) return null;
	const paths = Object.fromEntries((preview.items ?? []).map((i) => [i.track_id, i.output_path]));
	return namesOf(paths, preview.session_name ?? null);
}
