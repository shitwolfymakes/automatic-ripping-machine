// The sentence a delete or abandon confirmation adds about the job's raw rip
// folder, which the remove_raw_on_delete / remove_raw_on_abandon setting
// decides. Pure: callers pass the setting as the config store holds it (null
// until hydrated or when the config read failed) and the subject, so the bulk
// deletes can say "Each job's raw rip folder" and an abandon the partial rip.
const RAW_FILES_SETTING = 'Settings > Ripping > Raw files';

/** The subject for an abandon: the rip may have written nothing yet. */
export const PARTIAL_RIP_SUBJECT = 'Any partial rip in the raw folder';

export function rawFolderDeleteNote(removeRaw: boolean | null, subject = 'The raw rip folder'): string {
	if (removeRaw === null) return `${subject} is removed too, unless ${RAW_FILES_SETTING} says to keep it.`;
	return removeRaw ? `${subject} is removed too (${RAW_FILES_SETTING}).` : `${subject} is kept (${RAW_FILES_SETTING}).`;
}
