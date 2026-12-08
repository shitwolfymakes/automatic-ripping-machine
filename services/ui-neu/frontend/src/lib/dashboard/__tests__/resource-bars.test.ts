import { describe, expect, it } from 'vitest';
import { filesHref, storageRowLabel } from '../resource-bars';

describe('storageRowLabel', () => {
	it('names every folder on the filesystem', () => {
		expect(storageRowLabel(['MEDIA_ROOT', 'LOG_DIR'])).toBe('Media, Logs');
	});

	it('names the raw and ISO ingress folders', () => {
		expect(storageRowLabel(['RAW_ROOT', 'ISO_INGRESS_ROOT'])).toBe('Raw, ISO');
	});

	it('shows a root it has no name for by its key', () => {
		expect(storageRowLabel(['EXTRA_ROOT'])).toBe('EXTRA_ROOT');
	});
});

describe('filesHref', () => {
	it('links a known root to its files-browser root', () => {
		expect(filesHref('RAW_ROOT')).toBe('/files?root=RAW');
	});

	it('links staging to the read-only Staging root', () => {
		expect(filesHref('STAGING_ROOT')).toBe('/files?root=STAGING');
	});

	it('falls back to /files for a root the files browser does not have', () => {
		expect(filesHref('OTHER_ROOT')).toBe('/files');
	});
});
