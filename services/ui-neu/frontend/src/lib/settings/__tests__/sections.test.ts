import { describe, expect, it } from 'vitest';
import {
	fieldShown,
	foldSavedConfig,
	groupBlurb,
	legacyTab,
	sectionFields,
	settingsFieldHref,
	settingsTabFor
} from '../sections';
import type { SettingsData } from '$lib/api/settings';
import type { ConfigFieldMeta, SettingsGroup } from '$lib/types/api.gen';

const meta = (key: string, type = 'bool'): ConfigFieldMeta => ({
	key,
	group: 'Identification',
	tier: 'operator',
	label: key,
	help: '',
	type,
	editable: true
});

describe('sectionFields layout hints', () => {
	const IDENTITY_KEYS = [
		'provider_settings.thediscdb.enabled',
		'provider_settings.arm_server.enabled',
		'movie_sources',
		'episode_sources',
		'music_sources',
		'episode_match_tolerance_seconds',
		'movie_auto_apply',
		'episode_auto_apply',
		'tv_auto_apply',
		'movie_auto_pick_best',
		'tv_auto_pick_best',
		'music_auto_apply',
		'disc_hint_sources'
	];
	const SEARCH_KEYS = ['search_provider_movie', 'search_provider_tv', 'search_provider_music'];

	it('lays out Identification as a two-column Search card (music hidden) and the custom Identity card', () => {
		const fields = [...SEARCH_KEYS, ...IDENTITY_KEYS].map((k) => meta(k));
		const sections = sectionFields('Identification', fields);

		expect(sections.map((s) => s.title)).toEqual(['Search', 'Identity']);
		const [search, identity] = sections;
		expect(search.columns.map((col) => col.map((f) => f.key))).toEqual([
			['search_provider_movie'],
			['search_provider_tv']
		]);
		// Music has a single search service, so the select is owned but not rendered.
		expect(search.fields).toEqual([]);
		expect(sections.flatMap((s) => [...s.columns.flat(), ...s.fields]).map((f) => f.key)).not.toContain(
			'search_provider_music'
		);
		expect(search.custom).toBeUndefined();

		expect(identity.custom).toBe('identity');
		expect(identity.blurb).toBe('How ARM works out what a disc is before it rips, and when it trusts the answer.');
		expect(identity.columns).toEqual([]);
		expect(identity.fields).toEqual([]);
		expect(identity.advanced).toEqual([]);
	});

	it('gives the Search card one help line and hides the per-select help', () => {
		const sections = sectionFields(
			'Identification',
			SEARCH_KEYS.map((k) => meta(k))
		);
		expect(sections[0].note).toBe("The service the job page's search box uses for each media type.");
		expect(sections[0].hideFieldHelp).toBe(true);
	});

	it('words the Identification tab blurb', () => {
		expect(groupBlurb('Identification')).toBe('How ARM works out what a disc is, and where it looks titles up.');
	});

	const KEYS = ['tmdb', 'omdb', 'tvdb'].map((p) => `provider_settings.${p}.api_key`);
	const secret = (key: string): ConfigFieldMeta => ({ ...meta(key, 'string'), tier: 'secret' });

	it('lays out Keys as MakeMKV, the providers API keys, then each provider with other settings', () => {
		const sections = sectionFields('Keys', [
			...KEYS.map(secret),
			meta('provider_settings.thediscdb.refresh_days', 'int'),
			{ ...meta('makemkv_key', 'string'), tier: 'secret' }
		]);
		expect(sections.map((s) => s.title)).toEqual(['MakeMKV', 'API keys', 'TheDiscDB']);
		expect(sections[0].fields.map((f) => f.key)).toEqual(['makemkv_key']);
		expect(sections[1].fields.map((f) => f.key)).toEqual(KEYS);
		expect(sections[2].fields.map((f) => f.key)).toEqual(['provider_settings.thediscdb.refresh_days']);
	});

	it('drops the section entirely when none of its keys are present', () => {
		const sections = sectionFields('Identification', [meta('search_provider_movie', 'enum')]);
		expect(sections.map((s) => s.title)).toEqual(['Search']);
	});

	it('returns empty columns and advanced for a section that declares neither', () => {
		const sections = sectionFields('Keys', [secret(KEYS[0])]);
		const keys = sections.find((s) => s.title === 'API keys');
		expect(keys?.columns).toEqual([]);
		expect(keys?.advanced).toEqual([]);
		expect(keys?.fields.map((f) => f.key)).toEqual([KEYS[0]]);
	});

	it('puts unmapped fields in a trailing card titled after the group', () => {
		const sections = sectionFields('Keys', [meta('some_future_field')]);
		expect(sections).toHaveLength(1);
		expect(sections[0]).toMatchObject({ title: 'Keys', columns: [], advanced: [] });
		expect(sections[0].fields.map((f) => f.key)).toEqual(['some_future_field']);
	});

	it('gives each provider its own card, titled with its id until the provider list loads', () => {
		const sections = sectionFields('Keys', [
			meta('provider_settings.newprov.enabled'),
			meta('provider_settings.newprov.depth', 'int'),
			meta('provider_settings.other.on')
		]);
		expect(sections.map((s) => [s.title, s.fields.map((f) => f.key)])).toEqual([
			['newprov', ['provider_settings.newprov.enabled', 'provider_settings.newprov.depth']],
			['other', ['provider_settings.other.on']]
		]);
	});
});

describe('setup step field selection', () => {
	const f = (key: string, extra: Partial<ConfigFieldMeta> = {}): ConfigFieldMeta => ({
		key,
		group: 'Ripping',
		tier: 'operator',
		label: key,
		help: '',
		type: 'bool',
		editable: true,
		...extra
	});

	it('stepFields picks tagged fields across groups in setup_order, plus their part_of fields', async () => {
		const { stepFields } = await import('../sections');
		const groups = [
			{
				name: 'Ripping',
				fields: [
					f('hold_for_review', { part_of: 'auto_rip_on_insert' }),
					f('auto_rip_on_insert', { setup_step: 'discs', setup_order: 1, widget: 'disc_handling' }),
					f('block_on_miss')
				]
			},
			{ name: 'Keys', fields: [f('provider_settings.tmdb.api_key', { setup_step: 'metadata', setup_order: 1 })] }
		];
		expect(stepFields(groups, 'discs').map((x) => x.key)).toEqual(['auto_rip_on_insert', 'hold_for_review']);
		expect(stepFields(groups, 'metadata').map((x) => x.key)).toEqual(['provider_settings.tmdb.api_key']);
		expect(stepFields(groups, 'drives')).toEqual([]);
	});

	it('stepGroup wraps them in a synthetic group', async () => {
		const { stepGroup } = await import('../sections');
		const g = stepGroup(
			[
				{
					name: 'X',
					fields: [f('a', { setup_step: 'makemkv', setup_order: 2 }), f('b', { setup_step: 'makemkv', setup_order: 1 })]
				}
			],
			'makemkv'
		);
		expect(g.name).toBe('setup:makemkv');
		expect(g.fields.map((x) => x.key)).toEqual(['b', 'a']);
	});

	it('sectionFields never renders a part_of field on its own', () => {
		const out = sectionFields('Ripping', [
			f('auto_rip_on_insert', { widget: 'disc_handling' }),
			f('hold_for_review', { part_of: 'auto_rip_on_insert' }),
			f('manual_wait_seconds', { type: 'int' })
		]);
		const keys = out.flatMap((s) => [...s.columns.flat(), ...s.fields, ...s.advanced]).map((x) => x.key);
		expect(keys).toContain('auto_rip_on_insert');
		expect(keys).toContain('manual_wait_seconds');
		expect(keys).not.toContain('hold_for_review');
	});

	it('puts the minimum title length in its own Disc titles section, not a leftover Ripping one', () => {
		const out = sectionFields('Ripping', [f('auto_rip_on_insert'), f('min_title_length_seconds', { type: 'int' })]);
		const titles = out.find((s) => s.fields.some((x) => x.key === 'min_title_length_seconds'));
		expect(titles?.title).toBe('Disc titles');
		expect(out.map((s) => s.title)).not.toContain('Ripping');
	});

	it('puts the ISO rip limit in its own ISO Ripping section, not a leftover Ripping one', () => {
		const out = sectionFields('Ripping', [f('auto_rip_on_insert'), f('max_parallel_iso_rips', { type: 'int' })]);
		const iso = out.find((s) => s.fields.some((x) => x.key === 'max_parallel_iso_rips'));
		expect(iso?.title).toBe('ISO Ripping');
		expect(out.map((s) => s.title)).not.toContain('Ripping');
	});

	it('puts the end-on-completion toggle in a Disc reading section after the review gate', () => {
		const out = sectionFields('Ripping', [
			f('auto_rip_on_insert'),
			f('hold_for_review'),
			f('rip_method'),
			f('rip_auto_full_disc_percent'),
			f('rip_end_on_completion_message')
		]);
		const titles = out.map((s) => s.title);
		const reading = out.find((s) => s.title === 'Disc reading');
		expect(reading?.fields.map((x) => x.key)).toEqual([
			'rip_method',
			'rip_auto_full_disc_percent',
			'rip_end_on_completion_message'
		]);
		expect(reading?.blurb).toBe('How MakeMKV rips a DVD or Blu-ray.');
		expect(reading?.showWhen).toEqual({ rip_auto_full_disc_percent: { key: 'rip_method', is: 'auto' } });
		expect(titles.indexOf('Disc reading')).toBe(titles.indexOf('Review gate') + 1);
	});
});

describe('settingsTabFor', () => {
	it('keeps the config group names and lower-cases the screen tabs', () => {
		expect(settingsTabFor('Identification')).toBe('Identification');
		expect(settingsTabFor('Keys')).toBe('Keys');
		expect(settingsTabFor('Ripping')).toBe('Ripping');
		expect(settingsTabFor('Transcoding')).toBe('transcoding');
		expect(settingsTabFor('System')).toBe('system');
	});
});

describe('settingsFieldHref', () => {
	it("links to the tab of the field's own group, else to the field's anchor on this page", () => {
		const groups = [{ name: 'Keys', fields: [{ key: 'makemkv_key', label: 'MakeMKV key' }] }] as SettingsGroup[];
		expect(settingsFieldHref('makemkv_key', groups)).toBe('#Keys/makemkv_key');
		expect(settingsFieldHref('makemkv_key', undefined)).toBe('#setting-makemkv_key');
		expect(settingsFieldHref('not_a_field', groups)).toBe('#setting-not_a_field');
	});

	it('uses the screen tab id for a group that folds into one', () => {
		const groups = [{ name: 'Transcoding', fields: [{ key: 'transcode_enabled' }] }] as SettingsGroup[];
		expect(settingsFieldHref('transcode_enabled', groups)).toBe('#transcoding/transcode_enabled');
	});
});

describe('legacyTab', () => {
	it('maps retired tab names to their successors and leaves the rest alone', () => {
		expect(legacyTab('Metadata')).toBe('Identification');
		expect(legacyTab('appearance')).toBe('themes');
		expect(legacyTab('Ripping')).toBe('Ripping');
		expect(legacyTab('drives')).toBe('drives');
	});
});

describe('foldSavedConfig', () => {
	const KEY = 'provider_settings.tmdb.api_key';
	const withSchema = (config: Record<string, unknown>): SettingsData =>
		({
			config,
			schema: {
				groups: [
					{
						name: 'Keys',
						fields: [
							{ ...meta(KEY, 'str'), tier: 'secret' },
							{ ...meta('makemkv_key', 'str'), tier: 'secret' },
							{ ...meta('log_level', 'str') }
						]
					}
				]
			}
		}) as unknown as SettingsData;

	it('folds a plain value into the config', () => {
		const out = foldSavedConfig(withSchema({ log_level: 'INFO' }), { log_level: 'DEBUG' });
		expect(out.config).toEqual({ log_level: 'DEBUG' });
	});

	it('stores a saved secret as the masked sentinel, a provider key in its provider settings', () => {
		const config = { makemkv_key: null, provider_settings: { tmdb: { api_key: null, base_url: 'u' } } };
		const out = foldSavedConfig(withSchema(config), { [KEY]: 'abc', makemkv_key: 'M' });
		expect(out.config).toEqual({
			makemkv_key: '<hidden>',
			provider_settings: { tmdb: { api_key: '<hidden>', base_url: 'u' } }
		});
	});

	it('keeps a cleared secret as null', () => {
		const out = foldSavedConfig(withSchema({ provider_settings: { tmdb: { api_key: '<hidden>' } } }), { [KEY]: null });
		expect(out.config.provider_settings).toEqual({ tmdb: { api_key: null } });
	});

	it('keeps config keys and providers the payload does not name', () => {
		const config = { log_level: 'INFO', other: 1, provider_settings: { omdb: { api_key: '<hidden>' } } };
		const out = foldSavedConfig(withSchema(config), {
			log_level: 'DEBUG',
			'provider_settings.thediscdb.enabled': false
		});
		expect(out.config).toEqual({
			log_level: 'DEBUG',
			other: 1,
			provider_settings: { omdb: { api_key: '<hidden>' }, thediscdb: { enabled: false } }
		});
	});

	it('treats nothing as secret when the settings have no schema', () => {
		const settings = { config: { a: 1 } } as unknown as SettingsData;
		const out = foldSavedConfig(settings, { makemkv_key: 'abc' });
		expect(out.config).toEqual({ a: 1, makemkv_key: 'abc' });
	});

	it('returns a new object and leaves the input unchanged', () => {
		const settings = withSchema({ log_level: 'INFO' });
		const out = foldSavedConfig(settings, { log_level: 'DEBUG' });
		expect(out).not.toBe(settings);
		expect(settings.config).toEqual({ log_level: 'INFO' });
	});
});

describe('sectionFields: Transcoding', () => {
	const meta = (key: string, editable = true) => ({ key, group: 'Transcoding', editable }) as ConfigFieldMeta;

	it('leads with the toggle, hides the capability flag, claims the transcode limits for the custom concurrency section and puts stage copies (Performance) in their own section', () => {
		const sections = sectionFields('Transcoding', [
			meta('transcode_enabled'),
			meta('transcode_capable', false),
			meta('max_parallel_stages'),
			meta('max_parallel_transcodes'),
			meta('max_parallel_cpu_transcodes'),
			meta('max_parallel_audio_transcodes')
		]);
		expect(sections.map((s) => s.title)).toEqual([
			'Transcoding',
			'Transcode GPUs',
			'Transcode concurrency',
			'Performance'
		]);
		// Stage copies only pace real copies: off while staging sits inside raw.
		expect(sections[3].onlyWhen?.flag).toBe('stages_copy');
		expect(sections[0].fields.map((f) => f.key)).toEqual(['transcode_enabled']);
		expect(sections[1].custom).toBe('gpus');
		expect(sections[2].custom).toBe('concurrency');
		expect(sections[2].fields).toEqual([]);
		expect(sections[3].custom).toBeUndefined();
		expect(sections[3].fields.map((f) => f.key)).toEqual(['max_parallel_stages']);
	});

	it('keeps the keyless Transcode GPUs section when the concurrency section has no fields to show', () => {
		const sections = sectionFields('Transcoding', [meta('transcode_enabled')]);
		expect(sections.map((s) => [s.title, s.custom])).toEqual([
			['Transcoding', undefined],
			['Transcode GPUs', 'gpus']
		]);
	});
});

describe('the Transcoding behaviour settings', () => {
	it('sit in an Automatic changes section, last in Transcoding', () => {
		const sections = sectionFields('Transcoding', [
			meta('transcode_enabled'),
			meta('max_parallel_transcodes'),
			meta('transcode_deinterlace'),
			meta('transcode_hw_decode'),
			meta('transcode_ten_bit'),
			meta('transcode_language_lists')
		]);
		expect(sections.map((s) => s.title)).toEqual([
			'Transcoding',
			'Transcode GPUs',
			'Transcode concurrency',
			'Automatic changes'
		]);
		expect(sections[3].fields.map((f) => f.key)).toEqual([
			'transcode_deinterlace',
			'transcode_hw_decode',
			'transcode_ten_bit',
			'transcode_language_lists'
		]);
		expect(sections[3].blurb).toContain('HandBrake');
	});

	it('puts the two preferred language lists in a Languages section', () => {
		const sections = sectionFields('Transcoding', [meta('audio_languages'), meta('subtitle_languages')]);
		expect(sections.map((s) => s.title)).toEqual(['Transcode GPUs', 'Languages']);
		expect(sections[1].fields.map((f) => f.key)).toEqual(['audio_languages', 'subtitle_languages']);
	});
});

describe('the Defaults group', () => {
	it('is rendered on the Sessions tab, so its field links point there', () => {
		const groups = [{ name: 'Defaults', fields: [{ key: 'auto_transcode_on_idle' }] }] as SettingsGroup[];
		expect(settingsTabFor('Defaults')).toBe('sessions');
		expect(settingsFieldHref('auto_transcode_on_idle', groups)).toBe('#sessions/auto_transcode_on_idle');
	});
});

describe('fieldShown', () => {
	const section = { showWhen: { rip_auto_full_disc_percent: { key: 'rip_method', is: 'auto' } } };

	it('shows a conditional field only while its condition holds in the form', () => {
		expect(fieldShown(section, 'rip_auto_full_disc_percent', { rip_method: 'auto' })).toBe(true);
		expect(fieldShown(section, 'rip_auto_full_disc_percent', { rip_method: 'mkv_all' })).toBe(false);
		expect(fieldShown(section, 'rip_auto_full_disc_percent', {})).toBe(false);
	});

	it('always shows a field with no condition', () => {
		expect(fieldShown(section, 'rip_method', {})).toBe(true);
		expect(fieldShown({}, 'rip_method', {})).toBe(true);
	});
});
