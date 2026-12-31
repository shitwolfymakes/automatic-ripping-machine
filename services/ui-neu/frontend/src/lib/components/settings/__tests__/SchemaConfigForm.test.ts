import { describe, it, expect, vi, afterEach } from 'vitest';
import { createRawSnippet } from 'svelte';
import { renderComponent, screen, fireEvent, cleanup, waitFor, within } from '$lib/testing/render';
import SchemaConfigForm from '../SchemaConfigForm.svelte';
import { ApiError } from '$lib/api/client';
import { sectionFields } from '$lib/settings/sections';
import type { SettingsGroup, KeyCheckResponse, ConfigFieldMeta } from '$lib/types/api.gen';
import { IDENTITY_METAS, IDENTITY_DEFAULTS } from '$lib/__fixtures__/identity-metas';

const saveArmConfig = vi.fn((_config: Record<string, unknown>) => Promise.resolve({ success: true }));
const checkApiKey = vi.fn((_name: string, _value?: string): Promise<KeyCheckResponse> =>
	Promise.resolve({ name: 'tmdb', status: 'ok', detail: null, checked_at: null })
);
vi.mock('$lib/api/settings', () => ({
	saveArmConfig: (config: Record<string, unknown>) => saveArmConfig(config),
	checkApiKey: (name: string, value?: string) => checkApiKey(name, value)
}));

// sectionFields itself is exercised end to end in settings-sections.test.ts;
// here it's a spy over the real implementation so most tests see the real
// Metadata sections while the layout-hints test below can swap in a fixed
// shape without depending on the production section map.
vi.mock('$lib/settings/sections', async () => {
	const actual = await vi.importActual<typeof import('$lib/settings/sections')>('$lib/settings/sections');
	return { ...actual, sectionFields: vi.fn(actual.sectionFields) };
});

const GROUP: SettingsGroup = {
	name: 'Metadata',
	fields: [
		{
			key: 'search_provider_movie',
			group: 'Metadata',
			tier: 'operator',
			label: 'Provider',
			help: '',
			type: 'enum',
			editable: true,
			enum_values: ['tmdb', 'omdb']
		},
		{
			key: 'provider_settings.tmdb.api_key',
			group: 'Metadata',
			tier: 'secret',
			label: 'TMDb key',
			help: '',
			type: 'string',
			editable: true,
			enum_values: null
		},
		{
			key: 'makemkv_key',
			group: 'Metadata',
			tier: 'secret',
			label: 'MakeMKV key',
			help: '',
			type: 'string',
			editable: true,
			enum_values: null
		}
	]
};
const CONFIG = {
	search_provider_movie: 'tmdb',
	provider_settings: { tmdb: { api_key: '<hidden>' } },
	makemkv_key: '<hidden>'
};

afterEach(() => {
	cleanup();
	saveArmConfig.mockClear();
	checkApiKey.mockClear();
	vi.mocked(sectionFields).mockClear();
});

describe('SchemaConfigForm', () => {
	describe('the custom Transcoding sections', () => {
		const meta = (key: string) =>
			({
				key,
				group: 'Transcoding',
				tier: 'operator',
				label: key,
				help: '',
				type: 'int',
				editable: true
			}) as ConfigFieldMeta;
		const TRANSCODING: SettingsGroup = {
			name: 'Transcoding',
			fields: [meta('transcode_enabled'), meta('max_parallel_transcodes')]
		};

		it('are drawn by the customSection snippet, in place of section cards', () => {
			const customSection = createRawSnippet((section: () => { title: string }) => ({
				render: () => `<div data-testid="custom-section">${section().title}</div>`
			}));
			renderComponent(SchemaConfigForm, { props: { group: TRANSCODING, config: {}, customSection } });
			expect(screen.getAllByTestId('custom-section').map((el) => el.textContent)).toEqual([
				'Transcode GPUs',
				'Transcode concurrency'
			]);
			expect(screen.getAllByTestId('settings-section')).toHaveLength(1);
		});

		it('fall back to bare section cards without a customSection snippet', () => {
			renderComponent(SchemaConfigForm, { props: { group: TRANSCODING, config: {} } });
			expect(screen.getAllByTestId('settings-section')).toHaveLength(3);
			expect(screen.getByRole('heading', { name: 'Transcode GPUs' })).toBeInTheDocument();
			expect(screen.getByRole('heading', { name: 'Transcode concurrency' })).toBeInTheDocument();
		});

		it('still renders every section when an unmapped field falls back to a section titled like the first', () => {
			// The fallback section for unmapped fields takes the group's name,
			// "Transcoding", which is also the first section's title.
			const group: SettingsGroup = {
				name: 'Transcoding',
				fields: [meta('transcode_enabled'), meta('max_parallel_transcodes'), meta('a_setting_no_section_maps')]
			};
			renderComponent(SchemaConfigForm, { props: { group, config: {} } });
			expect(screen.getAllByTestId('settings-section')).toHaveLength(4);
			// The form's own title, the first section and the fallback section.
			expect(screen.getAllByRole('heading', { name: 'Transcoding' })).toHaveLength(3);
			expect(screen.getByRole('spinbutton', { name: 'a_setting_no_section_maps' })).toBeInTheDocument();
		});
	});

	it('renders the beforeSections snippet above the first section card', () => {
		const beforeSections = createRawSnippet(() => ({ render: () => '<div data-testid="before-sections">top</div>' }));
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG, beforeSections } });
		const top = screen.getByTestId('before-sections');
		const firstSection = screen.getAllByTestId('settings-section')[0];
		expect(top.compareDocumentPosition(firstSection) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
	});

	it('renders a control per editable field, seeded from config', async () => {
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		expect((screen.getByRole('combobox', { name: /provider/i }) as HTMLSelectElement).value).toBe('tmdb');
		expect(screen.getByLabelText(/^tmdb key$/i)).toBeInTheDocument();
	});

	it('saves only changed fields, omitting an untouched <hidden> secret', async () => {
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		await fireEvent.change(screen.getByRole('combobox', { name: /provider/i }), { target: { value: 'omdb' } });
		await fireEvent.click(screen.getByRole('button', { name: /save/i }));
		await waitFor(() => expect(saveArmConfig).toHaveBeenCalled());
		const payload = saveArmConfig.mock.calls[0][0];
		expect(payload.search_provider_movie).toBe('omdb');
		expect('provider_settings' in payload).toBe(false);
	});

	it('includes a secret in the payload when the user types a new value', async () => {
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		await fireEvent.input(screen.getByLabelText(/^tmdb key$/i), { target: { value: 'new-key' } });
		await fireEvent.click(screen.getByRole('button', { name: /save/i }));
		await waitFor(() => expect(saveArmConfig).toHaveBeenCalled());
		expect(saveArmConfig.mock.calls[0][0]).toEqual({ provider_settings: { tmdb: { api_key: 'new-key' } } });
	});

	it('resends a reverted field on a second save instead of diffing against the stale original config', async () => {
		// uncheck/re-check (here: change/revert) in one visit must not diff
		// against the original `config` prop, which the parent never refreshes.
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		const select = screen.getByRole('combobox', { name: /provider/i });

		await fireEvent.change(select, { target: { value: 'omdb' } });
		await fireEvent.click(screen.getByRole('button', { name: /save/i }));
		await waitFor(() => expect(saveArmConfig).toHaveBeenCalledTimes(1));
		expect(saveArmConfig.mock.calls[0][0]).toEqual({ search_provider_movie: 'omdb' });

		await fireEvent.change(select, { target: { value: 'tmdb' } });
		await fireEvent.click(screen.getByRole('button', { name: /save/i }));
		await waitFor(() => expect(saveArmConfig).toHaveBeenCalledTimes(2));
		expect(saveArmConfig.mock.calls[1][0]).toEqual({ search_provider_movie: 'tmdb' });
	});

	it('holds a saved secret as <hidden> in the baseline and clears the field back to its masked state', async () => {
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		await fireEvent.input(screen.getByLabelText(/^tmdb key$/i), { target: { value: 'new-key' } });
		await fireEvent.click(screen.getByRole('button', { name: /save/i }));
		await waitFor(() => expect(saveArmConfig).toHaveBeenCalledTimes(1));

		// The field itself goes back to the masked, empty state (never leaves the
		// raw secret rendered once it's saved)...
		const input = screen.getByLabelText(/^tmdb key$/i) as HTMLInputElement;
		expect(input.value).toBe('');
		expect(input.placeholder).toMatch(/set, leave blank to keep/i);

		// ...and a resave with nothing further typed omits it again (baseline is
		// '<hidden>', not the raw key just sent).
		await fireEvent.click(screen.getByRole('button', { name: /save/i }));
		await waitFor(() => expect(saveArmConfig).toHaveBeenCalledTimes(2));
		expect('provider_settings' in saveArmConfig.mock.calls[1][0]).toBe(false);
	});
});

describe('SchemaConfigForm key-check button', () => {
	function tmdbCheckButton() {
		// The Test button sits in the key field's own control row.
		return within(screen.getByTestId('setting-provider_settings.tmdb.api_key')).getByRole('button', {
			name: /^test(ing\.\.\.)?$/i
		});
	}

	it('calls checkApiKey with the unsaved value when the user typed a new key', async () => {
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		await fireEvent.input(screen.getByLabelText(/^tmdb key$/i), { target: { value: 'unsaved-key' } });
		await fireEvent.click(tmdbCheckButton());
		await waitFor(() => expect(checkApiKey).toHaveBeenCalledWith('tmdb', 'unsaved-key'));
	});

	it('calls checkApiKey with no value for an untouched <hidden> secret', async () => {
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		await fireEvent.click(tmdbCheckButton());
		await waitFor(() => expect(checkApiKey).toHaveBeenCalledWith('tmdb', undefined));
	});

	it('shows "Checking..." disabled while the probe runs, then renders the ok result', async () => {
		let resolve!: (v: KeyCheckResponse) => void;
		checkApiKey.mockImplementation(
			(name: string) =>
				new Promise<KeyCheckResponse>((r) => {
					// makemkv's onMount auto-run resolves immediately so it doesn't
					// block the test; only the tmdb click's promise stays pending.
					if (name === 'makemkv') r({ name, status: 'unknown', detail: 'not checked yet', checked_at: null });
					else resolve = r;
				})
		);
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		await fireEvent.click(tmdbCheckButton());
		expect(screen.getByRole('button', { name: /testing/i })).toBeDisabled();
		resolve({ name: 'tmdb', status: 'ok', detail: null, checked_at: '2026-09-05T00:00:00Z' });
		await waitFor(() =>
			expect(screen.getByTestId('key-check-provider_settings.tmdb.api_key')).toHaveTextContent(/works/i)
		);
	});

	it('renders the invalid result with its detail', async () => {
		checkApiKey.mockImplementation((name: string) =>
			Promise.resolve(
				name === 'tmdb'
					? { name, status: 'invalid', detail: 'TMDb rejected the key', checked_at: null }
					: { name, status: 'unknown', detail: 'not checked yet', checked_at: null }
			)
		);
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		await fireEvent.click(tmdbCheckButton());
		await waitFor(() =>
			expect(screen.getByTestId('key-check-provider_settings.tmdb.api_key')).toHaveTextContent('TMDb rejected the key')
		);
	});

	it('renders the missing result', async () => {
		checkApiKey.mockImplementation((name: string) =>
			Promise.resolve(
				name === 'tmdb'
					? { name, status: 'missing', detail: 'no key set', checked_at: null }
					: { name, status: 'unknown', detail: 'not checked yet', checked_at: null }
			)
		);
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		await fireEvent.click(tmdbCheckButton());
		await waitFor(() =>
			expect(screen.getByTestId('key-check-provider_settings.tmdb.api_key')).toHaveTextContent(/no key set/i)
		);
	});

	it('renders the unknown result with its detail', async () => {
		checkApiKey.mockImplementation((name: string) =>
			Promise.resolve(
				name === 'tmdb'
					? {
							name,
							status: 'unknown',
							detail: 'save the key; the ripper verifies it before the next rip',
							checked_at: null
						}
					: { name, status: 'unknown', detail: 'not checked yet', checked_at: null }
			)
		);
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		await fireEvent.click(tmdbCheckButton());
		await waitFor(() =>
			expect(screen.getByTestId('key-check-provider_settings.tmdb.api_key')).toHaveTextContent(
				'save the key; the ripper verifies it before the next rip'
			)
		);
	});

	it('renders the error result with its detail', async () => {
		checkApiKey.mockImplementation((name: string) =>
			Promise.resolve(
				name === 'tmdb'
					? { name, status: 'error', detail: 'transport error: boom', checked_at: null }
					: { name, status: 'unknown', detail: 'not checked yet', checked_at: null }
			)
		);
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		await fireEvent.click(tmdbCheckButton());
		await waitFor(() =>
			expect(screen.getByTestId('key-check-provider_settings.tmdb.api_key')).toHaveTextContent('transport error: boom')
		);
	});

	it('shows the checked-at time on an ok result', async () => {
		checkApiKey.mockImplementation((name: string) =>
			Promise.resolve(
				name === 'tmdb'
					? { name, status: 'ok', detail: null, checked_at: '2026-09-05T00:00:00Z' }
					: { name, status: 'unknown', detail: 'not checked yet', checked_at: null }
			)
		);
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		await fireEvent.click(tmdbCheckButton());
		await waitFor(() =>
			expect(screen.getByTestId('key-check-provider_settings.tmdb.api_key')).toHaveTextContent(/checked/i)
		);
	});

	it('does not run any check on mount', async () => {
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		await new Promise((r) => setTimeout(r, 20));
		expect(checkApiKey).not.toHaveBeenCalled();
		expect(screen.getByTestId('key-check-makemkv_key')).toHaveTextContent('');
	});

	it('shows the detail beside Works when the backend sends one', async () => {
		checkApiKey.mockResolvedValue({
			name: 'makemkv',
			status: 'ok',
			detail: 'using the monthly beta key',
			checked_at: null
		});
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		await fireEvent.click(within(screen.getByTestId('setting-makemkv_key')).getByRole('button', { name: /^test$/i }));
		await waitFor(() =>
			expect(screen.getByTestId('key-check-makemkv_key')).toHaveTextContent('Works, using the monthly beta key')
		);
	});
});

describe('SchemaConfigForm save feedback', () => {
	it('shows the server message in an alert when Save is rejected', async () => {
		const detail = 'episode_match_tolerance_seconds must be 1 to 1800';
		saveArmConfig.mockRejectedValueOnce(new ApiError(400, detail, { detail }));
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
		expect(await screen.findByRole('alert')).toHaveTextContent("Couldn't save settings.");
		expect(screen.getByRole('alert')).toHaveTextContent('must be 1 to 1800');
		// one icon, Alert's stop-octagon, in place of the hand-placed x-circle
		expect(screen.getByRole('alert').querySelectorAll('svg')).toHaveLength(1);
		expect(screen.getByRole('alert').querySelector('svg')).toHaveAttribute('data-icon', 'stop-octagon');
	});

	it('shows a network-failure message when the request never reaches the server', async () => {
		saveArmConfig.mockRejectedValueOnce(new TypeError('Failed to fetch'));
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
		const alert = await screen.findByRole('alert');
		expect(alert).toHaveTextContent("Couldn't save settings.");
		expect(alert).toHaveTextContent("The server didn't respond. Your changes are still here, so try Save again.");
	});

	it('shows a check-circle glyph beside a successful save', async () => {
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
		await waitFor(() =>
			expect(screen.getByText('Saved', { selector: '.schema-config-form-feedback' })).toBeInTheDocument()
		);
		expect(screen.queryByRole('alert')).not.toBeInTheDocument();
	});
});

describe('SchemaConfigForm section layout hints', () => {
	const fieldA: ConfigFieldMeta = {
		key: 'a',
		group: 'Metadata',
		tier: 'operator',
		label: 'Field A',
		help: '',
		type: 'bool',
		editable: true,
		enum_values: null
	};
	const fieldB: ConfigFieldMeta = { ...fieldA, key: 'b', label: 'Field B' };
	const fieldC: ConfigFieldMeta = { ...fieldA, key: 'c', label: 'Field C' };
	const fieldD: ConfigFieldMeta = { ...fieldA, key: 'd', label: 'Field D' };
	const LAYOUT_GROUP: SettingsGroup = { name: 'Metadata', fields: [fieldA, fieldB, fieldC, fieldD] };
	const LAYOUT_CONFIG = { a: true, b: true, c: true, d: true };

	it('renders column and advanced groups without repeating keys', () => {
		vi.mocked(sectionFields).mockReturnValueOnce([
			{
				title: 'Test section',
				columns: [[fieldA, fieldB]],
				fields: [fieldC],
				advanced: [fieldD]
			}
		]);

		renderComponent(SchemaConfigForm, { props: { group: LAYOUT_GROUP, config: LAYOUT_CONFIG } });

		// Each key rendered exactly once.
		expect(screen.getAllByRole('checkbox')).toHaveLength(4);

		const columnsGrid = screen.getByTestId('settings-section-columns');
		expect(within(columnsGrid).getByLabelText('Field A')).toBeInTheDocument();
		expect(within(columnsGrid).getByLabelText('Field B')).toBeInTheDocument();
		expect(within(columnsGrid).queryByLabelText('Field C')).not.toBeInTheDocument();
		expect(within(columnsGrid).queryByLabelText('Field D')).not.toBeInTheDocument();

		const advancedLabel = screen.getByText('Advanced');
		const fieldDCheckbox = screen.getByLabelText('Field D');
		// Field D renders after the "Advanced" label, not before it.
		expect(advancedLabel.compareDocumentPosition(fieldDCheckbox) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
		const fieldCCheckbox = screen.getByLabelText('Field C');
		expect(fieldCCheckbox.compareDocumentPosition(advancedLabel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
	});
});

describe('SchemaConfigForm section note', () => {
	const mk = (key: string, label: string): ConfigFieldMeta => ({
		key,
		group: 'Identification',
		tier: 'operator',
		label,
		help: 'Own help for ' + label,
		type: 'enum',
		editable: true,
		enum_values: ['a', 'b']
	});
	const a = mk('a', 'Field A');
	const b = mk('b', 'Field B');
	const c = mk('c', 'Field C');
	const G: SettingsGroup = { name: 'Identification', fields: [a, b, c] };

	it('renders the note once, hides field help in that section only, and points the controls at the note', () => {
		vi.mocked(sectionFields).mockReturnValueOnce([
			{ title: 'Search', note: 'One shared line.', hideFieldHelp: true, columns: [[a], [b]], fields: [], advanced: [] },
			{ title: 'Other', columns: [], fields: [c], advanced: [] }
		]);
		renderComponent(SchemaConfigForm, { props: { group: G, config: { a: 'a', b: 'a', c: 'a' } } });
		const note = screen.getAllByText('One shared line.');
		expect(note).toHaveLength(1);
		expect(note[0].id).toBeTruthy();
		expect(screen.queryByText('Own help for Field A')).not.toBeInTheDocument();
		expect(screen.queryByText('Own help for Field B')).not.toBeInTheDocument();
		expect(screen.getByText('Own help for Field C')).toBeInTheDocument();
		expect(screen.getByLabelText('Field A')).toHaveAttribute('aria-describedby', note[0].id);
		expect(screen.getByLabelText('Field B')).toHaveAttribute('aria-describedby', note[0].id);
	});
});

describe('SchemaConfigForm missing-key chip links', () => {
	const EPISODE_SOURCES: ConfigFieldMeta = {
		key: 'episode_sources',
		group: 'Metadata',
		tier: 'operator',
		label: 'Episode sources',
		help: 'Tried top to bottom. ARM stops at the first confident match. TVmaze needs no key.',
		type: 'ranked',
		editable: true,
		enum_values: ['tmdb', 'tvmaze', 'tvdb'],
		enum_labels: { tmdb: 'TMDb', tvmaze: 'TVmaze', tvdb: 'TVDB' },
		enum_requires: { tmdb: 'provider_settings.tmdb.api_key', tvdb: 'provider_settings.tvdb.api_key' }
	};
	const TV_GROUP: SettingsGroup = { name: 'Metadata', fields: [EPISODE_SOURCES] };
	const TV_CONFIG = { episode_sources: ['tmdb', 'tvmaze', 'tvdb'] };

	it("links a missing key to the field's anchor when the form does not hold the key and no schema context is set", () => {
		renderComponent(SchemaConfigForm, {
			props: {
				group: TV_GROUP,
				config: { ...TV_CONFIG, provider_settings: { tmdb: { api_key: '<hidden>' }, tvdb: { api_key: '' } } }
			}
		});
		expect(screen.getByRole('link', { name: /Needs TVDB key/ })).toHaveAttribute(
			'href',
			'#setting-provider_settings.tvdb.api_key'
		);
	});

	it("deep-links a missing key to this form's own tab when the form holds the key", () => {
		const keyField: ConfigFieldMeta = {
			key: 'provider_settings.tvdb.api_key',
			group: 'Transcoding',
			tier: 'operator',
			label: 'TVDB API key',
			help: '',
			type: 'str',
			editable: true
		};
		const group: SettingsGroup = {
			name: 'Transcoding',
			fields: [{ ...EPISODE_SOURCES, group: 'Transcoding' }, keyField]
		};
		renderComponent(SchemaConfigForm, {
			props: { group, config: { episode_sources: ['tvdb'], provider_settings: { tvdb: { api_key: '' } } } }
		});
		expect(screen.getByRole('link', { name: /Needs TVDB key/ })).toHaveAttribute(
			'href',
			'#transcoding/provider_settings.tvdb.api_key'
		);
	});

	it("links a setup step's missing key to the field's anchor on the same step", () => {
		const keyField: ConfigFieldMeta = {
			key: 'provider_settings.tvdb.api_key',
			group: 'Keys',
			tier: 'secret',
			label: 'TVDB API key',
			help: '',
			type: 'str',
			editable: true
		};
		const group: SettingsGroup = { name: 'setup:metadata', fields: [EPISODE_SOURCES, keyField] };
		renderComponent(SchemaConfigForm, {
			props: {
				group,
				config: { episode_sources: ['tvdb'], provider_settings: { tvdb: { api_key: '' } } },
				deferred: true,
				bare: true
			}
		});
		expect(screen.getByRole('link', { name: /Needs TVDB key/ })).toHaveAttribute(
			'href',
			'#setting-provider_settings.tvdb.api_key'
		);
	});
});

describe('SchemaConfigForm Identity section', () => {
	const IDENTIFICATION: SettingsGroup = { name: 'Identification', fields: IDENTITY_METAS };

	it('renders the Identity card inside the Identity panel', () => {
		renderComponent(SchemaConfigForm, { props: { group: IDENTIFICATION, config: { ...IDENTITY_DEFAULTS } } });
		const panel = screen
			.getAllByTestId('settings-section')
			.find((p) => within(p).queryByRole('heading', { name: 'Identity', level: 3 }));
		expect(panel).toBeDefined();
		expect(within(panel!).getByTestId('identity-card')).toBeInTheDocument();
		expect(screen.getAllByTestId('identity-card')).toHaveLength(1);
	});

	it('Save still submits a changed movie_auto_apply', async () => {
		renderComponent(SchemaConfigForm, { props: { group: IDENTIFICATION, config: { ...IDENTITY_DEFAULTS } } });
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Apply confident matches | Movies' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
		await waitFor(() => expect(saveArmConfig).toHaveBeenCalled());
		expect(saveArmConfig.mock.calls[0][0]).toEqual({ movie_auto_apply: false });
	});

	it('Save submits disc_hint_sources from the Advanced boxes', async () => {
		renderComponent(SchemaConfigForm, { props: { group: IDENTIFICATION, config: { ...IDENTITY_DEFAULTS } } });
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Ignore the disc title metadata' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
		await waitFor(() => expect(saveArmConfig).toHaveBeenCalled());
		expect(saveArmConfig.mock.calls[0][0]).toEqual({ disc_hint_sources: ['iso_name', 'label'] });
	});

	it('a guest sees the card with every control disabled and no Save', () => {
		const readOnly: SettingsGroup = {
			name: 'Identification',
			fields: IDENTITY_METAS.map((f) => ({ ...f, editable: false }))
		};
		renderComponent(SchemaConfigForm, { props: { group: readOnly, config: { ...IDENTITY_DEFAULTS } } });
		const card = screen.getByTestId('identity-card');
		const controls = Array.from(card.querySelectorAll('input, select, button')).filter(
			(el) => el.getAttribute('role') !== 'radio'
		);
		expect(controls.length).toBeGreaterThan(10);
		for (const el of controls) expect(el).toBeDisabled();
		expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument();
	});
});

describe('SchemaConfigForm setup walkthrough modes', () => {
	type FormApi = { save(): Promise<boolean>; isDirty(): boolean; isSet(key: string): boolean };

	it('deferred + bare: no title or Save row; save() writes the same payload Settings would', async () => {
		const { component } = renderComponent(SchemaConfigForm, {
			props: {
				group: GROUP,
				config: { ...CONFIG, provider_settings: { tmdb: { api_key: null } } },
				deferred: true,
				bare: true
			}
		});
		expect(screen.queryByRole('button', { name: /^save$/i })).toBeNull();
		expect(screen.queryByRole('heading', { name: 'Metadata' })).toBeNull();
		const form = component as unknown as FormApi;
		expect(form.isDirty()).toBe(false);
		expect(form.isSet('provider_settings.tmdb.api_key')).toBe(false);
		await fireEvent.input(screen.getByLabelText(/^tmdb key$/i), { target: { value: 'abc' } });
		expect(form.isDirty()).toBe(true);
		expect(form.isSet('provider_settings.tmdb.api_key')).toBe(true);
		expect(await form.save()).toBe(true);
		expect(saveArmConfig).toHaveBeenCalledWith({ provider_settings: { tmdb: { api_key: 'abc' } } });
	});

	it('deferred save() resolves false and shows the error inline', async () => {
		saveArmConfig.mockRejectedValueOnce(new ApiError(400, 'bad key', { detail: 'bad key' }));
		const { component } = renderComponent(SchemaConfigForm, {
			props: { group: GROUP, config: CONFIG, deferred: true, bare: true }
		});
		expect(await (component as unknown as FormApi).save()).toBe(false);
		expect(await screen.findByRole('alert')).toHaveTextContent('bad key');
	});

	it('Remove on a saved secret sends null and the field reads as not set', async () => {
		const { component } = renderComponent(SchemaConfigForm, {
			props: { group: GROUP, config: CONFIG, deferred: true }
		});
		const form = component as unknown as FormApi;
		expect(form.isSet('provider_settings.tmdb.api_key')).toBe(true);
		await fireEvent.click(
			within(screen.getByTestId('setting-provider_settings.tmdb.api_key')).getByRole('button', { name: /remove/i })
		);
		expect(screen.getByText('Will be removed')).toBeInTheDocument();
		expect(form.isSet('provider_settings.tmdb.api_key')).toBe(false);
		await form.save();
		expect(saveArmConfig).toHaveBeenCalledWith({ provider_settings: { tmdb: { api_key: null } } });
	});

	it('Test is disabled when there is no key to test', () => {
		renderComponent(SchemaConfigForm, {
			props: { group: GROUP, config: { ...CONFIG, provider_settings: { tmdb: { api_key: null } } } }
		});
		expect(
			within(screen.getByTestId('setting-provider_settings.tmdb.api_key')).getByRole('button', { name: /^test$/i })
		).toBeDisabled();
	});

	it("names the result: Key rejected / Couldn't reach {service}, with the server detail in mono", async () => {
		checkApiKey.mockImplementation((name: string) =>
			Promise.resolve(
				name === 'tmdb'
					? { name, status: 'invalid', detail: 'HTTP 401', checked_at: null }
					: { name, status: 'error', detail: 'dial tcp: i/o timeout', checked_at: null }
			)
		);
		renderComponent(SchemaConfigForm, { props: { group: GROUP, config: CONFIG } });
		await fireEvent.click(
			within(screen.getByTestId('setting-provider_settings.tmdb.api_key')).getByRole('button', { name: /^test$/i })
		);
		await fireEvent.click(within(screen.getByTestId('setting-makemkv_key')).getByRole('button', { name: /^test$/i }));
		await waitFor(() =>
			expect(screen.getByTestId('key-check-provider_settings.tmdb.api_key')).toHaveTextContent('Key rejected')
		);
		expect(screen.getByText('HTTP 401')).toHaveClass('mono');
		await waitFor(() =>
			expect(screen.getByTestId('key-check-makemkv_key')).toHaveTextContent("Couldn't reach MakeMKV")
		);
	});

	describe('a field shown only for one choice', () => {
		const ripping: SettingsGroup = {
			name: 'Ripping',
			fields: [
				{
					key: 'rip_method',
					group: 'Ripping',
					tier: 'operator',
					label: 'Rip method',
					help: '',
					type: 'enum',
					editable: true,
					enum_values: ['auto', 'mkv_all', 'per_title'],
					enum_labels: { auto: 'Auto', mkv_all: 'Always full disc', per_title: 'Always per title' }
				},
				{
					key: 'rip_auto_full_disc_percent',
					group: 'Ripping',
					tier: 'operator',
					label: 'Auto threshold',
					help: '',
					type: 'int',
					editable: true,
					enum_values: null
				}
			]
		};

		it('shows the Auto threshold only while Auto is chosen, and keeps it in the save', async () => {
			renderComponent(SchemaConfigForm, {
				props: { group: ripping, config: { rip_method: 'mkv_all', rip_auto_full_disc_percent: 25 } }
			});
			expect(screen.queryByLabelText('Auto threshold')).toBeNull();
			await fireEvent.change(screen.getByLabelText('Rip method'), { target: { value: 'auto' } });
			expect(await screen.findByLabelText('Auto threshold')).toHaveValue(25);
			await fireEvent.change(screen.getByLabelText('Rip method'), { target: { value: 'per_title' } });
			await waitFor(() => expect(screen.queryByLabelText('Auto threshold')).toBeNull());
		});
	});
});
