import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import ConfigSchemaField from '../ConfigSchemaField.svelte';
import type { ConfigFieldMeta } from '$lib/types/api.gen';

// The docs "i" beside each schema-driven setting: config.<key> from the registry.
const f = (over: Partial<ConfigFieldMeta>): ConfigFieldMeta => ({
	key: 'k',
	group: 'G',
	tier: 'operator',
	label: 'Label',
	help: 'Help',
	type: 'string',
	editable: true,
	enum_values: null,
	...over
});

const docs = (label: string) => screen.getByRole('link', { name: `Docs for ${label} (opens in a new tab)` });

afterEach(() => cleanup());

describe('ConfigSchemaField docs link', () => {
	it('links a mapped text field to its registry page, beside a label that names the input', () => {
		renderComponent(ConfigSchemaField, {
			props: {
				field: f({
					key: 'makemkv_key',
					label: 'MakeMKV key',
					signup_url: 'https://www.themoviedb.org/signup'
				}),
				value: ''
			}
		});
		expect(docs('MakeMKV key').getAttribute('href')).toContain('guide/makemkv');
		expect(docs('MakeMKV key')).toHaveAttribute('data-field-id', 'config.makemkv_key');
		const input = screen.getByRole('textbox', { name: 'MakeMKV key' });
		expect(document.querySelector('label.field-label')).toHaveAttribute('for', input.id);
		expect(screen.getByRole('link', { name: /Get a free key/ })).toHaveAttribute(
			'href',
			'https://www.themoviedb.org/signup'
		);
		expect(screen.getByText('Help')).toBeInTheDocument();
	});

	it("links a provider setting to the documentation its provider names, not the registry's", () => {
		renderComponent(ConfigSchemaField, {
			props: {
				field: f({ key: 'provider_settings.tvdb.api_key', tier: 'secret', label: 'TVDb API key' }),
				value: ''
			}
		});
		expect(docs('TVDb API key')).toHaveAttribute('href', 'https://github.com/thetvdb/v4-api');
		expect(docs('TVDb API key')).toHaveAttribute('data-field-id', 'config.provider_settings.tvdb.api_key');
	});

	it('shows no link for a provider setting without documentation', () => {
		renderComponent(ConfigSchemaField, {
			props: { field: f({ key: 'provider_settings.thediscdb.refreshed_at', label: 'Refreshed' }), value: '' }
		});
		expect(screen.queryByRole('link', { name: /^Docs for/ })).toBeNull();
	});

	it('shows no link for an opted-out field', () => {
		renderComponent(ConfigSchemaField, {
			props: { field: f({ key: 'BIND_PORT', type: 'int', label: 'Port' }), value: 8080 }
		});
		expect(screen.getByRole('spinbutton', { name: 'Port' })).toHaveAttribute('id', 'setting-control-BIND_PORT');
		expect(screen.queryByRole('link')).toBeNull();
	});

	it('labels a checkbox through for and links its docs outside the label', () => {
		renderComponent(ConfigSchemaField, {
			props: { field: f({ key: 'auto_rip_on_insert', type: 'bool', label: 'Auto-rip' }), value: false }
		});
		const box = screen.getByRole('checkbox', { name: 'Auto-rip' });
		const label = screen.getByText('Auto-rip');
		expect(label).toHaveAttribute('for', box.id);
		expect(label).not.toContainElement(docs('Auto-rip'));
		expect(docs('Auto-rip')).toHaveAttribute('href', '/help/guide/configuring-arm#rip--transcode-behaviour');
	});

	it('names a select and a secret through for', () => {
		renderComponent(ConfigSchemaField, {
			props: {
				field: f({ key: 'search_provider_movie', type: 'enum', label: 'Provider', enum_values: ['tmdb'] }),
				value: 'tmdb'
			}
		});
		expect(screen.getByRole('combobox', { name: 'Provider' })).toHaveAttribute(
			'id',
			'setting-control-search_provider_movie'
		);
		expect(docs('Provider')).toBeInTheDocument();
		cleanup();
		renderComponent(ConfigSchemaField, {
			props: { field: f({ key: 'makemkv_key', tier: 'secret', label: 'MakeMKV key' }), value: '' }
		});
		expect(document.getElementById('setting-control-makemkv_key')).toBe(screen.getByLabelText('MakeMKV key'));
		expect(docs('MakeMKV key').getAttribute('href')).toContain('guide/makemkv');
	});

	it('captions a ranked list and a read-only value, each with its link', () => {
		renderComponent(ConfigSchemaField, {
			props: {
				field: f({ key: 'movie_sources', type: 'ranked', label: 'Movie sources', enum_values: ['tmdb'] }),
				value: ['tmdb']
			}
		});
		expect(docs('Movie sources')).toBeInTheDocument();
		cleanup();
		renderComponent(ConfigSchemaField, {
			props: { field: f({ key: 'ARM_GPUS', editable: false, label: 'GPUs' }), value: 'all' }
		});
		expect(screen.getByText('GPUs').tagName).toBe('SPAN');
		expect(docs('GPUs').getAttribute('href')).toMatch(/^\/help\/guide\/hardware-transcoding/);
	});
});
