// Path string helpers.

/**
 * The last segment of a path once trailing slashes are dropped.
 * Returns '' for a missing or empty path.
 */
export function pathBasename(path: string | null | undefined): string {
	if (!path) return '';
	return path.split('/').findLast(Boolean) ?? '';
}

/**
 * Each non-empty segment of a slash-separated path, paired with the path up
 * to and including it ('a/b' gives a -> 'a', b -> 'a/b'). Empty segments
 * (leading, trailing or doubled slashes) are dropped. '' gives [].
 */
export function pathTrail(path: string): { label: string; path: string }[] {
	const trail: { label: string; path: string }[] = [];
	let accumulated = '';
	for (const label of path.split('/').filter(Boolean)) {
		accumulated = accumulated ? `${accumulated}/${label}` : label;
		trail.push({ label, path: accumulated });
	}
	return trail;
}

/** The folder part of a path, through its last slash: 'a/b/c.mkv' gives 'a/b/'; a bare name gives ''. */
export function pathDirname(path: string): string {
	return path.slice(0, path.lastIndexOf('/') + 1);
}

/** A file name without its extension; a leading dot is part of the name ('.hidden' stays). */
export function pathStem(file: string): string {
	const dot = file.lastIndexOf('.');
	return dot > 0 ? file.slice(0, dot) : file;
}

/** A file name's extension with its dot ('a.en.srt' gives '.srt'); '' for a name with none ('.hidden' has none). */
export function pathExtension(file: string): string {
	return file.slice(pathStem(file).length);
}

/** A path split after each slash ('a/b/' gives ['a/', 'b/']), so it can wrap only there; a trailing part with no
 * slash is kept as the last segment, and '' gives []. */
export function pathSegments(path: string): string[] {
	const parts = path.match(/[^/]*\//g) ?? [];
	const rest = path.slice(parts.join('').length);
	return rest ? [...parts, rest] : parts;
}
