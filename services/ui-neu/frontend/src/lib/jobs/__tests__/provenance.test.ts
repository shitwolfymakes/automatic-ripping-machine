import { describe, it, expect } from 'vitest';
import { isManual, provenanceLine } from '../provenance';

describe('provenanceLine', () => {
	it('names where a season came from', () => {
		expect(provenanceLine('season', { season: 'label' })).toBe('Season from the disc label');
		expect(provenanceLine('disc_number', { disc_number: 'manual' })).toBe('Disc number set by you');
		expect(provenanceLine('season', { season: 'episodes_tmdb' })).toBe('Season matched by TMDb');
		expect(provenanceLine('season', { season: 'iso_name' })).toBe('Season from the ISO file name');
		expect(provenanceLine('disc_number', { disc_number: 'bd_title' })).toBe('Disc number from the Blu-ray disc title');
		expect(provenanceLine('season', {})).toBeNull();
		expect(provenanceLine('season', null)).toBeNull();
		expect(provenanceLine('season', { season: 'bogus' })).toBeNull();
	});
});

describe('isManual', () => {
	it('is true only for a field whose provenance is manual', () => {
		expect(isManual({ edition: 'manual', role: 'thediscdb' }, 'edition')).toBe(true);
		expect(isManual({ edition: 'manual', role: 'thediscdb' }, 'role')).toBe(false);
		expect(isManual({}, 'edition')).toBe(false);
		expect(isManual(null, 'edition')).toBe(false);
		expect(isManual(undefined, 'edition')).toBe(false);
	});
});
