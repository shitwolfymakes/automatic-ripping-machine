import { describe, it, expect } from 'vitest';
import { provenanceLine } from '../provenance';

describe('provenanceLine', () => {
	it('names where a season came from', () => {
		expect(provenanceLine('season', { season: 'hint:volume_label' })).toBe('Season from the disc label');
		expect(provenanceLine('season', { season: 'hint:iso_name' })).toBe('Season from the file name');
		expect(provenanceLine('season', { season: 'hint:label' })).toBeNull();
		expect(provenanceLine('season', { season: 'hint:bd_title' })).toBe('Season from the Blu-ray disc title');
		expect(provenanceLine('disc_number', { disc_number: 'placement:disc_map' })).toBe('Disc number from TheDiscDB');
		expect(provenanceLine('disc_number', { disc_number: 'manual' })).toBe('Disc number set by you');
		expect(provenanceLine('season', { season: 'placement:episode_runtime:tmdb' })).toBe('Season matched by TMDb');
		expect(provenanceLine('season', {})).toBeNull();
		expect(provenanceLine('season', null)).toBeNull();
		expect(provenanceLine('season', { season: 'bogus' })).toBeNull();
		expect(provenanceLine('season', { season: 'label' })).toBeNull();
	});
});
