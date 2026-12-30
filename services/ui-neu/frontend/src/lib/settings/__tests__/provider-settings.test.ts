import { describe, expect, it } from 'vitest';
import type { ConfigFieldMeta, ProviderView, SettingsGroup } from '$lib/types/api.gen';
import { METADATA_PROVIDERS } from '$lib/__fixtures__/metadata-providers';
import { setMetadataProviders } from '$lib/stores/metadata-providers.svelte';
import {
	discKindsOf,
	expandProviderSettings,
	foldProviderValues,
	nestProviderSettings,
	parseProviderFieldKey,
	providerFieldKey,
	providerSwitchedOff,
	providerFieldMetas,
	providerDocsLink,
	providerSetting,
	withProviderValues
} from '../provider-settings';

const ANCHOR: ConfigFieldMeta = {
	key: 'provider_settings',
	group: 'Keys',
	tier: 'operator',
	label: 'Metadata providers',
	help: '',
	type: 'provider_settings',
	editable: true,
	setup_step: 'metadata',
	setup_order: 1
};

describe('form keys', () => {
	it('names a provider setting by provider and field, and reads the name back', () => {
		expect(providerFieldKey('tmdb', 'api_key')).toBe('provider_settings.tmdb.api_key');
		expect(parseProviderFieldKey('provider_settings.tmdb.api_key')).toEqual({ provider: 'tmdb', name: 'api_key' });
	});

	it.each([
		'makemkv_key',
		'provider_settings',
		'provider_settings.tmdb',
		'provider_settings.tmdb.a.b',
		'provider_settings..x'
	])('reads %s as no provider setting', (key) => {
		expect(parseProviderFieldKey(key)).toBeNull();
	});

	it('finds the listed provider and field a key names', () => {
		expect(providerSetting('provider_settings.tmdb.api_key')?.field.type).toBe('secret');
		expect(providerSetting('provider_settings.tmdb.nope')).toBeUndefined();
		expect(providerSetting('provider_settings.nope.api_key')).toBeUndefined();
		expect(providerSetting('makemkv_key')).toBeUndefined();
	});

	it('states the disc kinds of a disc database switch only', () => {
		expect(discKindsOf('provider_settings.arm_server.enabled')).toEqual(['dvd']);
		expect(discKindsOf('provider_settings.thediscdb.refresh_days')).toBeUndefined();
		expect(discKindsOf('makemkv_key')).toBeUndefined();
	});
});

describe('providerDocsLink', () => {
	it("reads a provider setting's doc_url as an external or a docs-site link", () => {
		expect(providerDocsLink('provider_settings.tmdb.api_key')).toEqual({
			type: 'external',
			url: 'https://developer.themoviedb.org/docs/getting-started'
		});
		expect(providerDocsLink('provider_settings.thediscdb.refresh_days')).toEqual({
			type: 'internal',
			page: 'guide/configuring-arm',
			section: 'Keys'
		});
		expect(providerDocsLink('provider_settings.thediscdb.refreshed_at')).toBeNull();
		expect(providerDocsLink('makemkv_key')).toBeUndefined();
	});

	it('links a docs-site page without a section', () => {
		const [tmdb] = METADATA_PROVIDERS;
		const fields = tmdb.settings_fields.map((f) => ({ ...f, doc_url: 'guide/metadata' }));
		setMetadataProviders([{ ...tmdb, settings_fields: fields }]);
		expect(providerDocsLink('provider_settings.tmdb.api_key')).toEqual({ type: 'internal', page: 'guide/metadata' });
		setMetadataProviders(METADATA_PROVIDERS);
	});
});

describe('providerFieldMetas', () => {
	const metas = providerFieldMetas(METADATA_PROVIDERS, ANCHOR);

	it('lists every editable provider setting, in provider then declaration order', () => {
		expect(metas.map((m) => m.key)).toEqual([
			'provider_settings.tmdb.api_key',
			'provider_settings.omdb.api_key',
			'provider_settings.tvdb.api_key',
			'provider_settings.arm_server.enabled',
			'provider_settings.thediscdb.enabled',
			'provider_settings.thediscdb.refresh_days'
		]);
	});

	it('renders a key as a secret the setup step asks for, and a switch or number as itself', () => {
		const byKey = Object.fromEntries(metas.map((m) => [m.key, m]));
		expect(byKey['provider_settings.tmdb.api_key']).toMatchObject({
			group: 'Keys',
			tier: 'secret',
			type: 'string',
			label: 'TMDb API key',
			help: 'The Movie Database API key (free; recommended).',
			signup_url: 'https://www.themoviedb.org/settings/api',
			setup_step: 'metadata',
			setup_order: 1
		});
		expect(byKey['provider_settings.thediscdb.enabled']).toMatchObject({
			group: 'Identification',
			tier: 'operator',
			type: 'bool',
			setup_step: null
		});
		expect(byKey['provider_settings.thediscdb.refresh_days']).toMatchObject({
			group: 'Keys',
			type: 'int',
			setup_order: null
		});
	});

	it('renders the other kinds of setting as text', () => {
		const field = { name: 'x', label: 'X', read_only: false, help: null, signup_url: null, disc_kinds: null };
		const provider = {
			id: 'p',
			settings_fields: (['string', 'url', 'datetime'] as const).map((type) => ({ ...field, name: type, type }))
		} as ProviderView;
		expect(providerFieldMetas([provider], ANCHOR).map((m) => [m.type, m.help])).toEqual([
			['string', ''],
			['string', ''],
			['string', '']
		]);
	});
});

describe('expandProviderSettings', () => {
	const groups: SettingsGroup[] = [
		{ name: 'Identification', fields: [{ ...ANCHOR, key: 'movie_sources', group: 'Identification' }] },
		{ name: 'Keys', fields: [ANCHOR, { ...ANCHOR, key: 'makemkv_key' }] }
	];

	it("replaces the provider settings field with the providers' fields, disc databases in Identification", () => {
		const [identification, keys] = expandProviderSettings(groups, METADATA_PROVIDERS);
		expect(identification.fields.map((f) => f.key)).toEqual([
			'movie_sources',
			'provider_settings.arm_server.enabled',
			'provider_settings.thediscdb.enabled'
		]);
		expect(keys.fields.map((f) => f.key)).toEqual([
			'makemkv_key',
			'provider_settings.tmdb.api_key',
			'provider_settings.omdb.api_key',
			'provider_settings.tvdb.api_key',
			'provider_settings.thediscdb.refresh_days'
		]);
	});

	it('leaves a schema without the provider settings field as it is', () => {
		const plain = [groups[0]];
		expect(expandProviderSettings(plain, METADATA_PROVIDERS)).toBe(plain);
	});
});

describe('providerSwitchedOff', () => {
	it('is true only for a provider whose enabled switch is false', () => {
		const settings = { thediscdb: { enabled: false }, arm_server: { enabled: true }, tmdb: { api_key: 'k' } };
		expect(providerSwitchedOff(settings, 'thediscdb')).toBe(true);
		expect(providerSwitchedOff(settings, 'arm_server')).toBe(false);
		expect(providerSwitchedOff(settings, 'tmdb')).toBe(false);
		expect(providerSwitchedOff(settings, 'tvmaze')).toBe(false);
		expect(providerSwitchedOff(null, 'thediscdb')).toBe(false);
		expect(providerSwitchedOff(undefined, 'thediscdb')).toBe(false);
	});
});

describe('form values', () => {
	it('adds each provider setting under its form key', () => {
		const config = { makemkv_key: null, provider_settings: { tmdb: { api_key: '<hidden>' }, tvmaze: null } };
		expect(withProviderValues(config)).toEqual({ ...config, 'provider_settings.tmdb.api_key': '<hidden>' });
		expect(withProviderValues({ a: 1 })).toEqual({ a: 1 });
	});

	it('nests a save by provider', () => {
		expect(
			nestProviderSettings({
				a: 1,
				'provider_settings.tmdb.api_key': 'k',
				'provider_settings.thediscdb.enabled': false
			})
		).toEqual({
			a: 1,
			provider_settings: { tmdb: { api_key: 'k' }, thediscdb: { enabled: false } }
		});
		expect(nestProviderSettings({ a: 1 })).toEqual({ a: 1 });
	});

	it('folds saved values into each provider settings, keeping the rest', () => {
		const config = { a: 1, provider_settings: { tmdb: { api_key: null, base_url: 'u' }, omdb: { api_key: 'o' } } };
		expect(foldProviderValues(config, { a: 2, 'provider_settings.tmdb.api_key': '<hidden>' })).toEqual({
			a: 2,
			provider_settings: { tmdb: { api_key: '<hidden>', base_url: 'u' }, omdb: { api_key: 'o' } }
		});
		expect(foldProviderValues({ a: 1 }, { 'provider_settings.x.on': true })).toEqual({
			a: 1,
			provider_settings: { x: { on: true } }
		});
		expect(foldProviderValues(config, { a: 3 })).toEqual({ ...config, a: 3 });
	});
});
