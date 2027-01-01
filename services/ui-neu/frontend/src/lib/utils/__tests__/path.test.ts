import { describe, it, expect } from 'vitest';
import { pathBasename, pathDirname, pathExtension, pathSegments, pathStem, pathTrail } from '../path';

describe('pathBasename', () => {
	it('returns an empty string for null, undefined and an empty path', () => {
		expect(pathBasename(null)).toBe('');
		expect(pathBasename(undefined)).toBe('');
		expect(pathBasename('')).toBe('');
	});

	it('returns a bare name unchanged', () => {
		expect(pathBasename('movie.mkv')).toBe('movie.mkv');
	});

	it('returns the last segment of a nested path', () => {
		expect(pathBasename('/data/out/movie.mkv')).toBe('movie.mkv');
	});

	it('drops one trailing slash', () => {
		expect(pathBasename('/data/out/movie/')).toBe('movie');
	});

	it('drops several trailing slashes', () => {
		expect(pathBasename('/data/out/movie///')).toBe('movie');
	});

	it('returns an empty string for the root path', () => {
		expect(pathBasename('/')).toBe('');
	});

	it.each([
		['a', 'a'],
		['a/b', 'b'],
		['/a/b/', 'b'],
		['a//', 'a'],
		['//', ''],
		['/', ''],
		['/a', 'a'],
		['a//b', 'b']
	])('returns the same basename for %j as before the rewrite', (input, expected) => {
		expect(pathBasename(input)).toBe(expected);
	});
});

describe('pathTrail', () => {
	it('returns an empty trail for an empty path', () => {
		expect(pathTrail('')).toEqual([]);
	});

	it('returns one entry for a single segment', () => {
		expect(pathTrail('a')).toEqual([{ label: 'a', path: 'a' }]);
	});

	it('pairs each of three segments with the path accumulated up to it', () => {
		expect(pathTrail('a/b/c')).toEqual([
			{ label: 'a', path: 'a' },
			{ label: 'b', path: 'a/b' },
			{ label: 'c', path: 'a/b/c' }
		]);
	});

	it.each([
		[
			'/a/b',
			[
				{ label: 'a', path: 'a' },
				{ label: 'b', path: 'a/b' }
			]
		],
		[
			'a/b/',
			[
				{ label: 'a', path: 'a' },
				{ label: 'b', path: 'a/b' }
			]
		],
		[
			'a//b',
			[
				{ label: 'a', path: 'a' },
				{ label: 'b', path: 'a/b' }
			]
		]
	])('drops the empty segments of %j', (input, expected) => {
		expect(pathTrail(input)).toEqual(expected);
	});
});

describe('pathDirname', () => {
	it('keeps the folder through its last slash', () => {
		expect(pathDirname('TV/BSG/Season 04/e01.mkv')).toBe('TV/BSG/Season 04/');
		expect(pathDirname('Season 04/')).toBe('Season 04/');
	});

	it('gives an empty folder for a bare name', () => {
		expect(pathDirname('e01.mkv')).toBe('');
	});
});

describe('pathStem', () => {
	it('drops the extension', () => {
		expect(pathStem('e01.mkv')).toBe('e01');
		expect(pathStem('Blade Runner (1982).en.srt')).toBe('Blade Runner (1982).en');
	});

	it('keeps a name with no extension and a leading-dot name', () => {
		expect(pathStem('e01')).toBe('e01');
		expect(pathStem('.hidden')).toBe('.hidden');
	});
});

describe('pathExtension', () => {
	it('is the last extension, with its dot', () => {
		expect(pathExtension('e01.mkv')).toBe('.mkv');
		expect(pathExtension('Blade Runner (1982).en.srt')).toBe('.srt');
	});

	it('is empty for a name with no extension and a leading-dot name', () => {
		expect(pathExtension('e01')).toBe('');
		expect(pathExtension('.hidden')).toBe('');
	});
});

describe('pathSegments', () => {
	it('splits after each slash', () => {
		expect(pathSegments('TV/BSG (2004)/Season 04/')).toEqual(['TV/', 'BSG (2004)/', 'Season 04/']);
		expect(pathSegments('/media/TV/')).toEqual(['/', 'media/', 'TV/']);
	});

	it('keeps a trailing part with no slash, and gives nothing for an empty path', () => {
		expect(pathSegments('Season 04')).toEqual(['Season 04']);
		expect(pathSegments('TV/Season 04')).toEqual(['TV/', 'Season 04']);
		expect(pathSegments('')).toEqual([]);
	});
});
