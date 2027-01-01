import { describe, it, expect } from 'vitest';
import {
	episodeEdit,
	episodeNumberError,
	parseEpisodeNumber,
	trackApplyBody,
	trackEpisodeBody,
	trackFilenameBody,
	trackTitleBody
} from '../track-edit';

describe('parseEpisodeNumber', () => {
	it.each([
		['3', 3],
		[' 4 ', 4],
		['1e2', 100],
		['0', 0],
		['-2', -2]
	])('parses %j as the number %d', (raw, expected) => {
		expect(parseEpisodeNumber(raw)).toBe(expected);
	});

	it.each([[''], ['   ']])('gives null for the blank %j', (raw) => {
		expect(parseEpisodeNumber(raw)).toBeNull();
	});

	it.each([['abc'], ['Infinity'], ['-Infinity']])('gives null for the non-finite %j', (raw) => {
		expect(parseEpisodeNumber(raw)).toBeNull();
	});
});

describe('episodeNumberError', () => {
	it.each([[''], ['  '], ['3'], [' 12 '], ['0']])('accepts %j', (raw) => {
		expect(episodeNumberError(raw)).toBeNull();
	});

	it.each([['3-4'], ['abc'], ['1e2'], ['-2'], ['2.5']])('rejects %j', (raw) => {
		expect(episodeNumberError(raw)).toBe('Enter a whole number, or clear the field');
	});
});

describe('episodeEdit', () => {
	it('sets the episode number by hand', () => {
		expect(episodeEdit(3)).toEqual({ episode_number: 3 });
	});

	it('hands a cleared episode back to the automatic placement', () => {
		expect(episodeEdit(null)).toEqual({ revert_fields: ['episode_number'] });
	});
});

describe('trackFilenameBody', () => {
	it('trims the custom filename', () => {
		expect(trackFilenameBody('  out.mkv  ')).toEqual({ custom_filename: 'out.mkv' });
	});

	it('sends a null filename when blank, returning to the template name', () => {
		expect(trackFilenameBody('   ')).toEqual({ revert_fields: ['custom_filename'] });
	});
});

describe('trackEpisodeBody', () => {
	it('sends the episode number and trimmed name', () => {
		expect(trackEpisodeBody({ episodeNumber: ' 3 ', episodeName: '  Pilot ' })).toEqual({
			episode_number: 3,
			episode_name: 'Pilot'
		});
	});

	it('sends nulls when blank', () => {
		expect(trackEpisodeBody({ episodeNumber: '  ', episodeName: '  ' })).toEqual({
			episode_number: null,
			episode_name: null
		});
	});

	it.each([
		['abc', null],
		['Infinity', null],
		['1e2', 100],
		[' 7 ', 7]
	])('reads %j as %s', (raw, want) => {
		expect(trackEpisodeBody({ episodeNumber: raw, episodeName: '' }).episode_number).toBe(want);
	});
});

describe('trackTitleBody', () => {
	const title = {
		title: ' Alien ',
		year: ' 1979 ',
		type: 'movie' as const,
		posterUrl: ' p.jpg ',
		edition: ' Final Cut '
	};

	it('trims the title and poster, sends the year as a number, role main for Movie', () => {
		const body = trackTitleBody(title);
		expect(body).toEqual({ title: 'Alien', year: 1979, role: 'main', poster_url: 'p.jpg', edition: 'Final Cut' });
		expect(Object.keys(body)).toEqual(['title', 'year', 'role', 'poster_url', 'edition']);
	});

	it('sends role episode for Series', () => {
		expect(trackTitleBody({ ...title, type: 'series' }).role).toBe('episode');
	});

	it('sends an undefined year when blank', () => {
		expect(trackTitleBody({ ...title, year: '  ' }).year).toBeUndefined();
	});

	it('sends an undefined year when it is not a number', () => {
		expect(trackTitleBody({ ...title, year: 'abc' }).year).toBeUndefined();
	});

	it('sends a null edition when blank, so a stored one is cleared', () => {
		expect(trackTitleBody({ ...title, edition: '  ' }).edition).toBeNull();
	});

	it('leaves the edition out when none is given, so a stored one stays', () => {
		const { edition: _omitted, ...rest } = title;
		expect(trackTitleBody(rest)).not.toHaveProperty('edition');
	});

	it('sends an undefined poster when blank', () => {
		expect(trackTitleBody({ ...title, posterUrl: '  ' }).poster_url).toBeUndefined();
	});
});

describe('trackApplyBody', () => {
	const title = { title: 'Alien', year: '1979', type: 'movie' as const, posterUrl: '', edition: '' };
	const episode = { episodeNumber: '3', episodeName: ' Pilot ' };

	it('sends the title edit alone when the episode was not changed', () => {
		expect(trackApplyBody(title, null)).toEqual(trackTitleBody(title));
	});

	it('adds the episode to the title edit', () => {
		expect(trackApplyBody(title, episode)).toEqual({
			...trackTitleBody(title),
			episode_number: 3,
			episode_name: 'Pilot'
		});
	});

	it('sends the episode alone with a blank title, so the track keeps the job title and year', () => {
		expect(trackApplyBody({ ...title, title: '  ' }, episode)).toEqual({ episode_number: 3, episode_name: 'Pilot' });
	});

	it('has nothing to send with a blank title and no episode change', () => {
		expect(trackApplyBody({ ...title, title: '' }, null)).toBeNull();
	});
});
