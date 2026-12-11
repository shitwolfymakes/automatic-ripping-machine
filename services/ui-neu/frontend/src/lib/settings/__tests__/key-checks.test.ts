import { describe, expect, it } from 'vitest';
import { keyCheckName, keyCheckService } from '../key-checks';

describe('keyCheckName', () => {
	it("names MakeMKV's check and each provider's whose key it checks", () => {
		expect(keyCheckName('makemkv_key')).toBe('makemkv');
		expect(keyCheckName('provider_settings.tmdb.api_key')).toBe('tmdb');
		expect(keyCheckName('provider_settings.tvdb.api_key')).toBe('tvdb');
	});

	it('names no check for a field that is no checked key', () => {
		expect(keyCheckName('provider_settings.thediscdb.refresh_days')).toBeUndefined();
		expect(keyCheckName('provider_settings.nope.api_key')).toBeUndefined();
		expect(keyCheckName('rip_method')).toBeUndefined();
	});
});

describe('keyCheckService', () => {
	it("names the service a field's check asks", () => {
		expect(keyCheckService('makemkv_key')).toBe('MakeMKV');
		expect(keyCheckService('provider_settings.omdb.api_key')).toBe('OMDb');
		expect(keyCheckService('provider_settings.nope.api_key')).toBe('provider_settings.nope.api_key');
	});
});
