import { describe, it, expect } from 'vitest';
import { rawFolderDeleteNote } from '../raw-delete-note';

describe('rawFolderDeleteNote', () => {
	it('says the raw rip folder is removed when the setting is on', () => {
		expect(rawFolderDeleteNote(true)).toBe('The raw rip folder is removed too (Settings > Ripping > Raw files).');
	});

	it('says the raw rip folder is kept when the setting is off', () => {
		expect(rawFolderDeleteNote(false)).toBe('The raw rip folder is kept (Settings > Ripping > Raw files).');
	});

	it('words it conditionally when the setting is not known', () => {
		expect(rawFolderDeleteNote(null)).toBe(
			'The raw rip folder is removed too, unless Settings > Ripping > Raw files says to keep it.'
		);
	});

	it('uses the subject it is given', () => {
		expect(rawFolderDeleteNote(false, "Each job's raw rip folder")).toBe(
			"Each job's raw rip folder is kept (Settings > Ripping > Raw files)."
		);
	});
});
