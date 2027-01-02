import { describe, expect, it } from 'vitest';
import { filesHref, storageBarColor, storageRowLabel, usageBarColor } from '../resource-bars';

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

describe('usageBarColor', () => {
	it('keeps the metric colour below 85 percent', () => {
		expect(usageBarColor(0, 'cpu')).toBe('cpu');
		expect(usageBarColor(84.9, 'mem')).toBe('mem');
	});

	it('warns from 85 percent and turns to danger from 95', () => {
		expect(usageBarColor(85, 'cpu')).toBe('warning');
		expect(usageBarColor(94.9, 'mem')).toBe('warning');
		expect(usageBarColor(95, 'cpu')).toBe('danger');
		expect(usageBarColor(100, 'mem')).toBe('danger');
	});
});

describe('storageBarColor', () => {
	it('reads the free space, not the percent: danger under 50 GB, warning under 250 GB', () => {
		expect(storageBarColor(49.9)).toBe('danger');
		expect(storageBarColor(50)).toBe('warning');
		expect(storageBarColor(249.9)).toBe('warning');
		expect(storageBarColor(250)).toBe('disk');
	});

	it('is the disk colour when the free space is unknown', () => {
		expect(storageBarColor(null)).toBe('disk');
	});
});
