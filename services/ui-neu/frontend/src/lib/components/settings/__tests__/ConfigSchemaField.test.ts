import { describe, it, expect, afterEach, vi } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent } from '$lib/testing/render';
import ConfigSchemaField from '../ConfigSchemaField.svelte';
import type { ConfigFieldMeta } from '$lib/types/api.gen';

// Provider API key fields, as the form keys them (`provider_settings.<provider id>.<field>`).
const TMDB_KEY = 'provider_settings.tmdb.api_key';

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

afterEach(() => cleanup());

describe('ConfigSchemaField', () => {
	it('renders a bool field as a checkbox', () => {
		renderComponent(ConfigSchemaField, {
			props: { field: f({ key: 'auto_rip_on_insert', type: 'bool', label: 'Auto-rip' }), value: true }
		});
		const cb = screen.getByRole('checkbox', { name: /auto-rip/i });
		expect((cb as HTMLInputElement).checked).toBe(true);
	});

	it('renders an enum field as a select with its options', () => {
		renderComponent(ConfigSchemaField, {
			props: {
				field: f({ key: 'search_provider_movie', type: 'enum', label: 'Provider', enum_values: ['tmdb', 'omdb'] }),
				value: 'tmdb'
			}
		});
		const sel = screen.getByRole('combobox', { name: /provider/i });
		expect((sel as HTMLSelectElement).value).toBe('tmdb');
		expect(screen.getByRole('option', { name: 'omdb' })).toBeInTheDocument();
	});

	it('masks a secret field whose value is the <hidden> sentinel', () => {
		renderComponent(ConfigSchemaField, {
			props: { field: f({ key: TMDB_KEY, type: 'string', tier: 'secret', label: 'TMDb key' }), value: '<hidden>' }
		});
		const input = screen.getByLabelText(/^tmdb key$/i) as HTMLInputElement;
		expect(input.type).toBe('password');
		expect(input.value).toBe('');
		expect(input.placeholder).toMatch(/set, leave blank to keep/i);
	});

	it('renders an editable:false field as read-only (no input)', () => {
		renderComponent(ConfigSchemaField, {
			props: {
				field: f({ key: 'RAW_ROOT', type: 'string', tier: 'infra', editable: false, label: 'Raw root' }),
				value: '/raw'
			}
		});
		expect(screen.getByText('/raw')).toBeInTheDocument();
		expect(screen.queryByRole('textbox', { name: /raw root/i })).not.toBeInTheDocument();
	});

	it('shows the label and help text', () => {
		renderComponent(ConfigSchemaField, {
			props: { field: f({ label: 'My Field', help: 'Some guidance' }), value: 'x' }
		});
		expect(screen.getByText('My Field')).toBeInTheDocument();
		expect(screen.getByText('Some guidance')).toBeInTheDocument();
	});

	it('gives the help text a stable id keyed to the field, for a ranked list to describe itself by', () => {
		renderComponent(ConfigSchemaField, {
			props: {
				field: f({ key: 'episode_sources', label: 'Episode sources', help: 'Tried top to bottom.' }),
				value: 'x'
			}
		});
		expect(screen.getByText('Tried top to bottom.')).toHaveAttribute('id', 'setting-help-episode_sources');
	});

	it('wires the ranked list to the help text via aria-describedby', () => {
		renderComponent(ConfigSchemaField, {
			props: {
				field: f({
					key: 'episode_sources',
					type: 'ranked',
					label: 'Episode sources',
					help: 'Tried top to bottom.',
					enum_values: ['tmdb', 'tvmaze'],
					enum_labels: { tmdb: 'TMDb', tvmaze: 'TVmaze' }
				}),
				value: ['tmdb']
			}
		});
		expect(screen.getByRole('list', { name: 'Episode sources' })).toHaveAttribute(
			'aria-describedby',
			'setting-help-episode_sources'
		);
	});

	it.each([
		['int', 'spinbutton'],
		['string', 'textbox'],
		['enum', 'combobox']
	])('names a %s control by labelledBy instead of its own label', (type, role) => {
		document.body.insertAdjacentHTML('beforeend', '<h4 id="lane-title">CPU video encodes</h4>');
		renderComponent(ConfigSchemaField, {
			props: {
				field: f({ type, label: 'Max parallel CPU encodes', enum_values: ['a'] }),
				value: '',
				labelledBy: 'lane-title'
			}
		});
		expect(screen.getByRole(role, { name: 'CPU video encodes' })).toBeInTheDocument();
		expect(screen.queryByText('Max parallel CPU encodes')).toBeNull();
		document.getElementById('lane-title')?.remove();
	});

	it('names a secret control by labelledBy instead of its own label', () => {
		document.body.insertAdjacentHTML('beforeend', '<h4 id="key-title">Key</h4>');
		renderComponent(ConfigSchemaField, {
			props: { field: f({ type: 'string', tier: 'secret', label: 'API key' }), value: '', labelledBy: 'key-title' }
		});
		expect(screen.getByLabelText('Key')).toBeInTheDocument();
		expect(screen.queryByText('API key')).toBeNull();
		document.getElementById('key-title')?.remove();
	});

	it('renders an int field as a compact number input that emits numbers', async () => {
		renderComponent(ConfigSchemaField, {
			props: { field: f({ type: 'int', label: 'Match tolerance (seconds)' }), value: 300 }
		});
		const input = screen.getByRole('spinbutton', { name: 'Match tolerance (seconds)' });
		expect(input).toHaveClass('field-control', 'field-control-number');
		expect(input).toHaveAttribute('step', '1');
		await fireEvent.input(input, { target: { value: '120' } });
		expect(input).toHaveValue(120);
	});

	it('shows enum labels while keeping raw values', () => {
		renderComponent(ConfigSchemaField, {
			props: {
				field: f({ type: 'enum', enum_values: ['tmdb', 'omdb'], enum_labels: { tmdb: 'TMDb', omdb: 'OMDb' } }),
				value: 'tmdb'
			}
		});
		const option = screen.getByRole('option', { name: 'TMDb' }) as HTMLOptionElement;
		expect(option.value).toBe('tmdb');
	});

	it('renders a ranked field as a labelled list', () => {
		renderComponent(ConfigSchemaField, {
			props: {
				field: f({
					key: 'episode_sources',
					type: 'ranked',
					label: 'Episode sources',
					enum_values: ['tmdb', 'tvmaze', 'tvdb'],
					enum_labels: { tmdb: 'TMDb', tvmaze: 'TVmaze', tvdb: 'TVDB' }
				}),
				value: ['tmdb']
			}
		});
		expect(screen.getByRole('list', { name: 'Episode sources' })).toBeInTheDocument();
	});

	it('renders a ranked, non-editable field as plain text with no list', () => {
		renderComponent(ConfigSchemaField, {
			props: {
				field: f({
					key: 'episode_sources',
					type: 'ranked',
					label: 'Episode sources',
					editable: false,
					enum_values: ['tmdb', 'tvmaze', 'tvdb'],
					enum_labels: { tmdb: 'TMDb', tvmaze: 'TVmaze', tvdb: 'TVDB' }
				}),
				value: ['tvmaze', 'tmdb']
			}
		});
		expect(screen.getByText('TVmaze, TMDb')).toBeInTheDocument();
		expect(screen.queryByRole('list')).not.toBeInTheDocument();
	});
});

describe('ConfigSchemaField key rows', () => {
	it('links to the signup page and shows a saved secret as Saved', () => {
		renderComponent(ConfigSchemaField, {
			props: {
				field: f({
					key: TMDB_KEY,
					type: 'string',
					tier: 'secret',
					label: 'TMDb key',
					signup_url: 'https://example.test/k'
				}),
				value: '<hidden>'
			}
		});
		const link = screen.getByRole('link', { name: /get a free key/i });
		expect(link).toHaveAttribute('href', 'https://example.test/k');
		expect(link).toHaveAttribute('target', '_blank');
		expect(screen.getByText('Saved')).toBeInTheDocument();
	});

	it('toggles a secret between hidden and visible', async () => {
		renderComponent(ConfigSchemaField, {
			props: { field: f({ key: TMDB_KEY, type: 'string', tier: 'secret', label: 'TMDb key' }), value: 'abc' }
		});
		const input = screen.getByLabelText('TMDb key') as HTMLInputElement;
		expect(input.type).toBe('password');
		await fireEvent.click(screen.getByRole('button', { name: /show hidden value/i }));
		expect(input.type).toBe('text');
	});

	it('Remove clears the value and reports it', async () => {
		const onclear = vi.fn();
		renderComponent(ConfigSchemaField, {
			props: {
				field: f({ key: TMDB_KEY, type: 'string', tier: 'secret', label: 'TMDb key' }),
				value: '<hidden>',
				onclear
			}
		});
		await fireEvent.click(screen.getByRole('button', { name: /remove/i }));
		expect(onclear).toHaveBeenCalled();
		expect(screen.getByText('Will be removed')).toBeInTheDocument();
	});

	it('renders a languages field as labelled chips, and adding a language extends the list', async () => {
		renderComponent(ConfigSchemaField, {
			props: {
				field: f({ key: 'audio_languages', type: 'languages', label: 'Audio languages', help: 'Preferred order' }),
				value: ['eng']
			}
		});
		expect(screen.getByText('English (eng)')).toBeInTheDocument();
		expect(screen.getByText('Preferred order')).toBeInTheDocument();
		await fireEvent.input(screen.getByLabelText('Add value'), { target: { value: 'Japanese' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Add' }));
		expect(screen.getByText('English (eng)')).toBeInTheDocument();
		expect(screen.getByText('Japanese (jpn)')).toBeInTheDocument();
	});
});
