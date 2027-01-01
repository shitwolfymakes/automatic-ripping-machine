import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, cleanup, waitFor, fireEvent, within } from '$lib/testing/render';
import SettingsPage from '../+page.svelte';
import { fetchSettings } from '$lib/api/settings';
import { fetchDrives, fetchDriveDiagnostic } from '$lib/api/drives';
import { fetchGpus } from '$lib/api/gpus';
import { get } from 'svelte/store';
import {
	removeRawOnAbandon,
	removeRawOnDelete,
	setRemoveRawOnAbandon,
	setRemoveRawOnDelete,
	setTranscoderEnabled,
	setTranscodeRuntimeEnabled,
	transcodeRuntimeEnabled
} from '$lib/stores/config';
import type { DriveView } from '$lib/types/api.gen';
import { IDENTITY_METAS, IDENTITY_DEFAULTS } from '$lib/__fixtures__/identity-metas';
import slimSchema from '$lib/handbrake/__tests__/fixtures/slim-schema.json';
import { handbrakeSchema } from '$lib/stores/handbrake-schema.svelte';
import { stopEncoderEvents } from '$lib/stores/encoders.svelte';

function drive(over: Partial<DriveView> = {}): DriveView {
	return {
		id: 'drv_1',
		hostname: 'arm-ripper-abc',
		device_path: '/dev/sr0',
		display_name: null,
		status: 'online',
		last_seen_at: null,
		media_status: null,
		media_status_at: null,
		default_session_id: null,
		rip_speed: null,
		drive_mode: null,
		uhd_capable: null,
		prescan_timeout: null,
		scan_idle_timeout_seconds: null,
		created_at: null,
		updated_at: null,
		lifecycle: 'enrolled',
		present: true,
		identity_kind: 'by_id',
		serial: 'AAAABBBB000E',
		by_id_name: 'usb-X_AAAABBBB000E-0:0',
		vendor: 'PIONEER',
		model: 'BD-RW BDR-S12JX',
		last_error: null,
		current_job: null,
		...over
	} as DriveView;
}

// Per-test override of the fetchSettings mock with a custom config patch.
function withConfig(patch: Record<string, unknown>) {
	vi.mocked(fetchSettings).mockResolvedValueOnce({
		config: { ...mockConfig, ...patch },
		schema: mockSchema,
		infra: { RAW_ROOT: '/raw' },
		arm_config: {},
		transcoder_config: null
	} as never);
}

// The schema-driven config shape. The page reads `settings.config` (values),
// `settings.schema.groups` (structure → tabs + fields), and `settings.infra`
// (System read-only values).
const mockSchema = {
	groups: [
		{
			name: 'Identification',
			fields: [
				{
					key: 'search_provider_movie',
					group: 'Identification',
					tier: 'operator',
					label: 'Search movies with',
					help: '',
					type: 'enum',
					editable: true,
					enum_values: ['tmdb', 'omdb']
				}
			]
		},
		{
			name: 'Keys',
			fields: [
				{
					key: 'provider_settings.tmdb.api_key',
					group: 'Keys',
					tier: 'secret',
					label: 'TMDb API key',
					help: '',
					type: 'string',
					editable: true,
					enum_values: null
				}
			]
		},
		{
			name: 'Ripping',
			fields: [
				{
					key: 'auto_rip_on_insert',
					group: 'Ripping',
					tier: 'operator',
					label: 'Auto-rip on insert',
					help: '',
					type: 'bool',
					editable: true,
					enum_values: null
				},
				{
					key: 'block_on_miss',
					group: 'Ripping',
					tier: 'operator',
					label: 'Block on miss',
					help: '',
					type: 'bool',
					editable: true,
					enum_values: null
				},
				{
					key: 'min_title_length_seconds',
					group: 'Ripping',
					tier: 'operator',
					label: 'Minimum title length (seconds)',
					help: 'Titles shorter than this are not listed or ripped.',
					type: 'int',
					editable: true,
					enum_values: null
				},
				{
					key: 'remove_raw_on_abandon',
					group: 'Ripping',
					tier: 'operator',
					label: 'Remove raw files when a job is abandoned',
					help: '',
					type: 'bool',
					editable: true,
					enum_values: null
				},
				{
					key: 'remove_raw_on_delete',
					group: 'Ripping',
					tier: 'operator',
					label: 'Remove raw files when a job is deleted',
					help: '',
					type: 'bool',
					editable: true,
					enum_values: null
				}
			]
		},
		{
			name: 'Transcoding',
			fields: [
				{
					key: 'transcode_enabled',
					group: 'Transcoding',
					tier: 'operator',
					label: 'Enable transcoding',
					help: '',
					type: 'bool',
					editable: true,
					enum_values: null
				},
				{
					key: 'transcode_capable',
					group: 'Transcoding',
					tier: 'infra',
					label: 'Transcode capable',
					help: '',
					type: 'bool',
					editable: false,
					enum_values: null
				},
				{
					key: 'max_parallel_transcodes',
					group: 'Transcoding',
					tier: 'operator',
					label: 'Max parallel transcodes',
					help: '',
					type: 'int',
					editable: true,
					enum_values: null
				}
			]
		},
		{
			name: 'Defaults',
			fields: [
				{
					key: 'auto_transcode_on_idle',
					group: 'Defaults',
					tier: 'operator',
					label: 'Apply these defaults automatically after each rip',
					help: '',
					type: 'bool',
					editable: true,
					enum_values: null
				},
				{
					key: 'miss_media_type',
					group: 'Defaults',
					tier: 'operator',
					label: 'Treat unidentified video discs as',
					help: '',
					type: 'enum',
					editable: true,
					enum_values: ['movie', 'tv']
				}
			]
		},
		{
			name: 'Notifications',
			fields: [
				{
					key: 'notifications_enabled',
					group: 'Notifications',
					tier: 'operator',
					label: 'Enable notifications',
					help: '',
					type: 'bool',
					editable: true,
					enum_values: null
				}
			]
		},
		{
			name: 'System',
			fields: [
				{
					key: 'RAW_ROOT',
					group: 'System',
					tier: 'infra',
					label: 'Raw root',
					help: '',
					type: 'string',
					editable: false,
					enum_values: null
				}
			]
		}
	]
};

const mockConfig = {
	search_provider_movie: 'omdb',
	provider_settings: { tmdb: { api_key: '<hidden>' } },
	auto_rip_on_insert: true,
	block_on_miss: true,
	min_title_length_seconds: 120,
	remove_raw_on_delete: true,
	remove_raw_on_abandon: true,
	// The column's real default: a ripper-only box still has it true, so the
	// not-capable branch must render the locked toggle off regardless.
	transcode_enabled: true,
	transcode_capable: true,
	auto_transcode_on_idle: false,
	miss_media_type: 'movie',
	max_parallel_transcodes: 2,
	notifications_enabled: false
};

vi.mock('$lib/api/settings', () => ({
	fetchSettings: vi.fn(() =>
		Promise.resolve({
			config: mockConfig,
			schema: mockSchema,
			infra: { RAW_ROOT: '/raw' },
			arm_config: {},
			transcoder_config: null
		})
	),
	// SchemaConfigForm imports saveArmConfig for the Save button.
	saveArmConfig: vi.fn(() => Promise.resolve({ success: true }))
}));

vi.mock('$lib/api/drives', () => ({
	fetchDrives: vi.fn(() => Promise.resolve([])),
	updateDrive: vi.fn(() => Promise.resolve()),
	unenrollDrive: vi.fn(() => Promise.resolve()),
	enrollDrive: vi.fn(() => Promise.resolve()),
	ignoreDrive: vi.fn(() => Promise.resolve()),
	unignoreDrive: vi.fn(() => Promise.resolve()),
	fetchDriveDiagnostic: vi.fn(() => Promise.resolve({ drives: [], system: [] })),
	rescanDrives: vi.fn(() =>
		Promise.resolve({ online: 0, stale: 0, detected: 0, enrolled: 0, ignored: 0, absent: 0, pruned: 0 })
	)
}));

vi.mock('$lib/api/sessions', () => ({
	fetchSessions: vi.fn(() => Promise.resolve([])),
	fetchSession: vi.fn(),
	createSession: vi.fn(),
	updateSession: vi.fn(),
	deleteSession: vi.fn(),
	cloneSession: vi.fn(),
	previewTemplate: vi.fn()
}));

vi.mock('$lib/api/session-routes', () => ({
	fetchSessionRoutes: vi.fn(() => Promise.resolve([])),
	upsertSessionRoute: vi.fn(),
	deleteSessionRoute: vi.fn()
}));

vi.mock('$lib/api/rip-presets', () => ({
	fetchRipPresets: vi.fn(() => Promise.resolve([])),
	createRipPreset: vi.fn(),
	updateRipPreset: vi.fn(),
	deleteRipPreset: vi.fn()
}));

vi.mock('$lib/api/transcode-presets', () => ({
	fetchTranscodePresets: vi.fn(() => Promise.resolve([])),
	createTranscodePreset: vi.fn(),
	updateTranscodePreset: vi.fn(),
	deleteTranscodePreset: vi.fn()
}));

// The transcode profile editor loads the HandBrake schema and the encoder list, and its encoders
// store follows transcode.events: keep jsdom off the network and off a real socket.
vi.mock('$lib/api/handbrake-schema', () => ({
	fetchHandbrakeSchema: vi.fn().mockRejectedValue(new Error('No HandBrake schema loaded yet')),
	fetchBuiltinPreset: vi.fn(),
	refreshHandbrakeSchema: vi.fn()
}));
vi.mock('$lib/api/encoders', () => ({ fetchEncoders: vi.fn(() => Promise.resolve([])) }));
vi.mock('$lib/api/ws', () => ({ wsClient: { start: vi.fn(), subscribe: vi.fn(() => () => {}) } }));

vi.mock('$lib/api/themes', () => ({
	uploadTheme: vi.fn(() => Promise.resolve()),
	deleteTheme: vi.fn(() => Promise.resolve())
}));

vi.mock('$lib/api/gpus', () => ({
	fetchGpus: vi.fn(() => Promise.resolve([])),
	updateGpu: vi.fn(),
	deleteGpu: vi.fn()
}));

vi.mock('$lib/stores/theme', async () => {
	const { writable } = await import('svelte/store');
	return { theme: writable('dark'), toggleTheme: vi.fn() };
});

vi.mock('$lib/stores/color-scheme', async () => {
	const { writable } = await import('svelte/store');
	return {
		colorScheme: writable('default'),
		COLOR_SCHEMES: [{ id: 'default', label: 'Default', swatch: '#3b82f6', tokens: {}, mode: 'dark' }],
		schemeLocksMode: writable(false),
		allSchemes: writable([{ id: 'default', label: 'Default', swatch: '#3b82f6', tokens: {}, mode: 'dark' }]),
		loadThemesFromApi: vi.fn()
	};
});

vi.mock('$lib/api/maintenance', () => ({
	fetchImageCacheStats: vi.fn(() => Promise.resolve({ count: 5, size_bytes: 5242880, size_mb: '5.0' })),
	clearImageCache: vi.fn(() => Promise.resolve({ success: true, cleared: 5, freed_bytes: 5242880 }))
}));

vi.mock('$lib/api/channels', () => ({
	fetchChannels: vi.fn(() =>
		Promise.resolve([
			{
				id: 1,
				type: 'apprise',
				name: 'Family Discord',
				enabled: true,
				config: { type: 'apprise', url: 'discord://a/b' },
				subscribed_events: ['job.started'],
				templates: {},
				last_fired_at: null,
				last_success_at: null,
				last_error: null
			}
		])
	),
	fetchServices: vi.fn(() =>
		Promise.resolve({
			featured: ['discord'],
			services: [
				{
					id: 'discord',
					name: 'Discord',
					docs_url: '',
					setup_url: '',
					url_scheme: 'discord',
					required_fields: [],
					advanced_fields: []
				}
			]
		})
	),
	fetchEventTypes: vi.fn(() =>
		Promise.resolve([
			{
				key: 'rip.completed',
				label: 'Rip completed',
				variables: ['job_title', 'drive_id'],
				default_title: 'ARM: rip completed - {job_title}',
				default_body: '{job_title} finished ripping on drive {drive_id}.'
			}
		])
	),
	fetchDispatches: vi.fn(() => Promise.resolve([])),
	createChannel: vi.fn(() => Promise.resolve({ id: 2 })),
	updateChannel: vi.fn(() => Promise.resolve({ id: 1 })),
	deleteChannel: vi.fn(() => Promise.resolve({})),
	testSendChannel: vi.fn(() => Promise.resolve({ ok: true, error: null })),
	composeUrl: vi.fn(() => Promise.resolve({ url: 'discord://a/b' })),
	testConfig: vi.fn(() => Promise.resolve({ ok: true, error: null }))
}));

vi.mock('$lib/stores/polling', async () => {
	const { writable } = await import('svelte/store');
	return {
		// A minimal fake that actually calls the fetcher on start()/refresh(),
		// so tests can assert on data that flows from e.g. fetchDrives.
		createPollingStore: vi.fn((fetcher: () => Promise<unknown>, initialValue: unknown) => {
			const data = writable(initialValue);
			async function load() {
				try {
					data.set(await fetcher());
				} catch {
					// ignore — tests that care about errors use the error store directly
				}
			}
			return {
				subscribe: data.subscribe,
				data,
				loading: writable(false),
				error: writable(null),
				initialized: writable(true),
				refresh: vi.fn(load),
				start: vi.fn(load),
				stop: vi.fn()
			};
		})
	};
});

// The raw-files settings are module-level store state: each test starts with
// both unknown, whatever an earlier test set.
beforeEach(() => {
	setRemoveRawOnDelete(null);
	setRemoveRawOnAbandon(null);
});

describe('Settings Page', () => {
	afterEach(() => {
		cleanup();
		// Tab clicks write window.location.hash; jsdom persists it across tests,
		// which would leave the next render on a non-default tab. Reset so each
		// test starts on the default Identification tab.
		window.location.hash = '';
		// transcoderEnabled is a real (unmocked) store shared across tests in
		// this file; reset to the capable default so it doesn't leak.
		setTranscoderEnabled(true);
		setTranscodeRuntimeEnabled(true);
	});

	// Render the page and wait for the tab bar to settle. API Keys is the
	// default tab, but every config-group tab is in the DOM (the inactive ones
	// hidden), so the Identification form's provider <select> appearing once
	// settings load is still the readiness signal. ("Identification" text
	// appears in both the tab button and the form heading, so it isn't a
	// unique signal.)
	async function renderAndWait() {
		renderComponent(SettingsPage);
		await waitFor(() => {
			expect(screen.getByRole('combobox', { name: /search movies with/i, hidden: true })).toBeInTheDocument();
		});
	}

	// Render, then switch to a top-level tab by its label.
	async function renderAndOpenTab(tab: string) {
		await renderAndWait();
		await fireEvent.click(screen.getAllByText(tab)[0]);
	}

	describe('rendering', () => {
		it('renders the Interface tab with the stats toggle and dashboard layout', async () => {
			await renderAndOpenTab('Interface');
			expect(screen.getByRole('switch', { name: /show resource stats/i })).toBeInTheDocument();
			expect(screen.getByRole('radio', { name: /cards/i })).toBeInTheDocument();
			expect(screen.getByRole('radio', { name: /table/i })).toBeInTheDocument();
		});

		it('maps a legacy #appearance hash to the Themes tab', async () => {
			window.location.hash = '#appearance';
			renderComponent(SettingsPage);
			await waitFor(() => {
				expect(screen.getByLabelText('Dark mode')).toBeInTheDocument();
			});
			expect(screen.queryByText('Image Cache')).toBeNull();
		});

		it('renders page title', () => {
			renderComponent(SettingsPage);
			expect(screen.getByText('Settings')).toBeInTheDocument();
		});

		it('lists the tabs in order: API Keys, Identification, Ripping, then the screen tabs', async () => {
			await renderAndWait();
			expect(screen.getAllByRole('tab').map((t) => t.textContent?.trim())).toEqual([
				'API Keys',
				'Identification',
				'Ripping',
				'Sessions',
				'Transcoding',
				'Notifications',
				'Interface',
				'Themes',
				'Drives',
				'Users',
				'System'
			]);
		});

		it('maps a legacy #Metadata hash to the Identification tab', async () => {
			window.location.hash = '#Metadata';
			await renderAndWait();
			expect(screen.getByRole('tab', { name: 'Identification' })).toHaveAttribute('aria-selected', 'true');
		});

		it.each(['#Keys/provider_settings.tmdb.api_key', '#Metadata/provider_settings.tmdb.api_key'])(
			'deep-links %s to the field on the Keys tab: scrolls, focuses and highlights it',
			async (hash) => {
				window.location.hash = hash;
				const scrollIntoView = vi.fn();
				Element.prototype.scrollIntoView = scrollIntoView;
				renderComponent(SettingsPage);
				await waitFor(() => {
					expect(screen.getByLabelText(/^tmdb api key$/i)).toHaveFocus();
				});
				expect(screen.getByRole('tab', { name: 'API Keys' })).toHaveAttribute('aria-selected', 'true');
				expect(scrollIntoView).toHaveBeenCalled();
				expect(screen.getByTestId('setting-provider_settings.tmdb.api_key').className).toContain(
					'settings-field-highlight'
				);
			}
		);

		it('deep-links #Keys/makemkv_key to the MakeMKV field, with MakeMKV as the first section', async () => {
			window.location.hash = '#Keys/makemkv_key';
			Element.prototype.scrollIntoView = vi.fn();
			vi.mocked(fetchSettings).mockResolvedValueOnce({
				config: { ...mockConfig, makemkv_key: '', provider_settings: { tmdb: { api_key: '' } } },
				schema: {
					groups: [
						mockSchema.groups[0],
						{
							name: 'Keys',
							fields: ['provider_settings.tmdb.api_key', 'makemkv_key'].map((key) => ({
								key,
								group: 'Keys',
								tier: 'secret',
								label: key === 'makemkv_key' ? 'MakeMKV key' : 'TMDB API key',
								help: '',
								type: 'string',
								editable: true,
								enum_values: null
							}))
						},
						...mockSchema.groups.slice(2)
					]
				},
				infra: { RAW_ROOT: '/raw' },
				arm_config: {},
				transcoder_config: null
			} as never);
			renderComponent(SettingsPage);
			await waitFor(() => expect(screen.getByLabelText(/^makemkv key$/i)).toHaveFocus());
			const headings = screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent);
			expect(headings.slice(0, 2)).toEqual(['MakeMKV', 'API keys']);
		});

		it('opens on the API Keys tab, with the Identification form and its provider select one tab over', async () => {
			await renderAndWait();
			expect(screen.getByRole('tab', { name: 'API Keys' })).toHaveAttribute('aria-selected', 'true');
			expect(screen.queryByRole('combobox', { name: /search movies with/i })).toBeNull();
			await fireEvent.click(screen.getByRole('tab', { name: 'Identification' }));
			expect(screen.getByRole('combobox', { name: /search movies with/i })).toBeInTheDocument();
		});

		it('renders the Ripping config tab', async () => {
			await renderAndWait();
			await fireEvent.click(screen.getByRole('tab', { name: 'Ripping' }));
			await waitFor(() => expect(screen.getByRole('checkbox', { name: /auto-rip on insert/i })).toBeInTheDocument());
		});

		it("saving the Ripping tab refreshes the delete dialogs' raw-files setting", async () => {
			const { saveArmConfig } = await import('$lib/api/settings');
			vi.mocked(saveArmConfig).mockClear();
			setRemoveRawOnDelete(true);
			await renderAndOpenTab('Ripping');
			await fireEvent.click(await screen.findByRole('checkbox', { name: /remove raw files when a job is deleted/i }));
			await fireEvent.click(screen.getByRole('button', { name: /^save/i }));
			await waitFor(() => expect(vi.mocked(saveArmConfig)).toHaveBeenCalledWith({ remove_raw_on_delete: false }));
			await waitFor(() => expect(get(removeRawOnDelete)).toBe(false));
		});

		it("saving the Ripping tab refreshes the abandon dialogs' raw-files setting", async () => {
			const { saveArmConfig } = await import('$lib/api/settings');
			vi.mocked(saveArmConfig).mockClear();
			setRemoveRawOnAbandon(true);
			await renderAndOpenTab('Ripping');
			await fireEvent.click(await screen.findByRole('checkbox', { name: /remove raw files when a job is abandoned/i }));
			await fireEvent.click(screen.getByRole('button', { name: /^save/i }));
			await waitFor(() => expect(vi.mocked(saveArmConfig)).toHaveBeenCalledWith({ remove_raw_on_abandon: false }));
			await waitFor(() => expect(get(removeRawOnAbandon)).toBe(false));
			expect(get(removeRawOnDelete)).toBeNull();
		});

		it('a Ripping save without either raw-files key leaves both settings alone', async () => {
			const { saveArmConfig } = await import('$lib/api/settings');
			vi.mocked(saveArmConfig).mockClear();
			setRemoveRawOnDelete(true);
			await renderAndOpenTab('Ripping');
			await fireEvent.click(await screen.findByRole('checkbox', { name: /auto-rip on insert/i }));
			await fireEvent.click(screen.getByRole('button', { name: /^save/i }));
			await waitFor(() => expect(vi.mocked(saveArmConfig)).toHaveBeenCalledWith({ auto_rip_on_insert: false }));
			expect(get(removeRawOnDelete)).toBe(true);
			expect(get(removeRawOnAbandon)).toBeNull();
		});

		it('renders the minimum title length on the Ripping tab', async () => {
			await renderAndWait();
			await fireEvent.click(screen.getByRole('tab', { name: 'Ripping' }));
			const input = await screen.findByRole('spinbutton', { name: /minimum title length/i });
			expect(input).toHaveValue(120);
			expect(screen.getByRole('heading', { name: 'Disc titles' })).toBeInTheDocument();
		});

		it('does not render a Music tab', async () => {
			await renderAndWait();
			expect(screen.queryByText('Music')).not.toBeInTheDocument();
		});

		it('renders a Sessions tab', async () => {
			await renderAndWait();
			expect(screen.getByRole('tab', { name: 'Sessions' })).toBeInTheDocument();
		});

		it('does not render a Rip Presets tab', async () => {
			await renderAndWait();
			expect(screen.queryByRole('button', { name: 'Rip Presets' })).not.toBeInTheDocument();
		});

		it('does not render a Transcode Presets tab', async () => {
			await renderAndWait();
			expect(screen.queryByRole('button', { name: 'Transcode Presets' })).not.toBeInTheDocument();
		});

		it('shows Themes tab', async () => {
			await renderAndWait();
			const matches = screen.getAllByText('Themes');
			expect(matches.length).toBeGreaterThanOrEqual(1);
		});

		it('image cache section loads when Interface tab active', async () => {
			await renderAndOpenTab('Interface');
			await waitFor(() => {
				expect(screen.getByText('Image Cache')).toBeInTheDocument();
			});
			// Verify cache stats are rendered
			await waitFor(() => {
				expect(screen.getByText(/5 cached images/)).toBeInTheDocument();
				expect(screen.getByText(/5\.0 MB/)).toBeInTheDocument();
			});
			// Verify Clear Cache button exists
			expect(screen.getByText('Clear Cache')).toBeInTheDocument();
		});

		it('shows cache feedback after clearing image cache', async () => {
			await renderAndOpenTab('Interface');
			await waitFor(() => {
				expect(screen.getByText('Clear Cache')).toBeInTheDocument();
			});
			// Click Clear Cache to open confirm dialog
			await fireEvent.click(screen.getByText('Clear Cache'));
			// Confirm the dialog — confirmLabel is "Clear"
			await waitFor(() => {
				expect(screen.getByText('Clear Image Cache')).toBeInTheDocument();
			});
			const clearBtns = screen.getAllByText('Clear');
			await fireEvent.click(clearBtns[clearBtns.length - 1]);
			// Verify feedback message appears
			await waitFor(() => {
				expect(screen.getByText(/Cleared 5 cached images/)).toBeInTheDocument();
			});
		});

		it('shows dark mode toggle when scheme does not lock mode', async () => {
			await renderAndOpenTab('Themes');
			await waitFor(() => {
				expect(screen.getByText('Dark Mode')).toBeInTheDocument();
			});
			expect(screen.getByLabelText('Dark mode')).toBeInTheDocument();
			expect(screen.getByText('Toggle between light and dark mode.')).toBeInTheDocument();
		});

		it('calls toggleTheme when dark mode switch is clicked', async () => {
			const { toggleTheme } = await import('$lib/stores/theme');
			await renderAndOpenTab('Themes');
			await waitFor(() => {
				expect(screen.getByLabelText('Dark mode')).toBeInTheDocument();
			});
			await fireEvent.click(screen.getByLabelText('Dark mode'));
			expect(toggleTheme).toHaveBeenCalled();
		});

		it('shows "Locked by theme" when schemeLocksMode is true', async () => {
			const { schemeLocksMode } = await import('$lib/stores/color-scheme');
			const { writable } = await import('svelte/store');
			const locked = writable(true);
			Object.assign(schemeLocksMode, { set: locked.set, subscribe: locked.subscribe, update: locked.update });

			await renderAndOpenTab('Themes');
			await waitFor(() => {
				expect(screen.getByText('Locked by theme')).toBeInTheDocument();
			});
			expect(screen.queryByLabelText('Dark mode')).not.toBeInTheDocument();
		});

		it('notifications tab renders the channels UI when notifications are enabled', async () => {
			withConfig({ notifications_enabled: true });
			await renderAndOpenTab('Notifications');
			// Channels UI is gated on the master toggle (enabled here).
			await waitFor(() => expect(screen.getByText('Family Discord')).toBeInTheDocument());
			expect(screen.getByRole('button', { name: /add channel/i })).toBeInTheDocument();
			expect(screen.getByText('Channels')).toBeInTheDocument();
		});

		it('hides the channels UI and shows a hint when notifications are disabled', async () => {
			// default mockConfig has notifications_enabled: false
			await renderAndOpenTab('Notifications');
			await waitFor(() => expect(screen.getByText(/notifications are disabled/i)).toBeInTheDocument());
			expect(screen.queryByText('Family Discord')).not.toBeInTheDocument();
			// the master toggle (a switch, not a checkbox — auto-saves, no Save button)
			expect(screen.getByRole('switch', { name: /enable notifications/i })).toBeInTheDocument();
		});

		it('master toggle auto-saves on click (no Save button)', async () => {
			const { saveArmConfig } = await import('$lib/api/settings');
			await renderAndOpenTab('Notifications');
			await waitFor(() => expect(screen.getByRole('switch', { name: /enable notifications/i })).toBeInTheDocument());
			await fireEvent.click(screen.getByRole('switch', { name: /enable notifications/i }));
			await waitFor(() => expect(vi.mocked(saveArmConfig)).toHaveBeenCalledWith({ notifications_enabled: true }));
			// the channels UI appears immediately (optimistic) without a Save action
			await waitFor(() => expect(screen.getByText('Family Discord')).toBeInTheDocument());
		});

		it('saves the Notifications event history and folds the saved value back into the page', async () => {
			const { saveArmConfig } = await import('$lib/api/settings');
			vi.mocked(saveArmConfig).mockClear();
			const groups = mockSchema.groups.map((g) =>
				g.name === 'Notifications'
					? {
							...g,
							fields: [
								...g.fields,
								{
									key: 'event_retention_days',
									group: 'Notifications',
									tier: 'operator',
									label: 'Keep events for (days)',
									help: '',
									type: 'int',
									editable: true,
									enum_values: null
								}
							]
						}
					: g
			);
			vi.mocked(fetchSettings).mockResolvedValueOnce({
				config: { ...mockConfig, event_retention_days: 30 },
				schema: { groups },
				infra: { RAW_ROOT: '/raw' },
				arm_config: {},
				transcoder_config: null
			} as never);
			await renderAndOpenTab('Notifications');
			const field = await screen.findByLabelText('Keep events for (days)');
			await fireEvent.input(field, { target: { value: '7' } });
			await fireEvent.click(screen.getByRole('button', { name: /^save/i }));
			await waitFor(() => expect(vi.mocked(saveArmConfig)).toHaveBeenCalledWith({ event_retention_days: 7 }));
			// The tab remounts from the page's config, so 7 shows only if the page folded the save in.
			await fireEvent.click(screen.getAllByText('Drives')[0]);
			await fireEvent.click(screen.getAllByText('Notifications')[0]);
			await waitFor(() => expect(screen.getByLabelText('Keep events for (days)')).toHaveValue(7));
		});

		it('renders drives tab with collapsible diagnostics toggle', async () => {
			await renderAndOpenTab('Drives');
			await waitFor(() => {
				expect(screen.getByText('Drive Diagnostics')).toBeInTheDocument();
			});
			// Run Check button should not be visible when collapsed
			expect(screen.queryByText('Run Check')).not.toBeInTheDocument();
		});

		it('saves the Drives schema group and folds the saved value back into the page', async () => {
			const { saveArmConfig } = await import('$lib/api/settings');
			vi.mocked(saveArmConfig).mockClear();
			vi.mocked(fetchSettings).mockResolvedValueOnce({
				config: { ...mockConfig, drive_scan_interval_seconds: 30 },
				schema: {
					groups: [
						...mockSchema.groups,
						{
							name: 'Drives',
							fields: [
								{
									key: 'drive_scan_interval_seconds',
									group: 'Drives',
									tier: 'operator',
									label: 'Drive scan interval (seconds)',
									help: '',
									type: 'int',
									editable: true
								}
							]
						}
					]
				},
				infra: { RAW_ROOT: '/raw' },
				arm_config: {},
				transcoder_config: null
			} as never);
			await renderAndOpenTab('Drives');
			const field = await screen.findByLabelText('Drive scan interval (seconds)');
			await fireEvent.input(field, { target: { value: '45' } });
			await fireEvent.click(screen.getByRole('button', { name: /^save/i }));
			await waitFor(() => expect(vi.mocked(saveArmConfig)).toHaveBeenCalledWith({ drive_scan_interval_seconds: 45 }));
			await waitFor(() => expect(screen.getByLabelText('Drive scan interval (seconds)')).toHaveValue(45));
		});

		it('renders enrolled cards, detected/ignored lists, and maintenance buttons', async () => {
			vi.mocked(fetchDrives).mockResolvedValueOnce([
				drive({ id: 'drv_enrolled', lifecycle: 'enrolled', display_name: 'Main Drive' }),
				drive({ id: 'drv_detected', lifecycle: 'detected' }),
				drive({ id: 'drv_ignored', lifecycle: 'ignored' })
			]);
			await renderAndOpenTab('Drives');
			await waitFor(() => expect(screen.getByText('Main Drive')).toBeInTheDocument());
			expect(screen.getByTestId('detected-row-drv_detected')).toBeInTheDocument();
			expect(screen.getByTestId('ignored-toggle')).toBeInTheDocument();
			expect(screen.getByTestId('drive-rescan')).toBeInTheDocument();
			expect(screen.getByTestId('drive-force-rescan')).toBeInTheDocument();
		});

		it('diagnostics panel renders system notes and per-drive fields, with Issues Found', async () => {
			vi.mocked(fetchDriveDiagnostic).mockResolvedValueOnce({
				drives: [
					{
						id: 'drv_1',
						lifecycle: 'enrolled',
						present: false,
						identity_kind: 'by_id',
						device_path: '/dev/sr0',
						status: 'offline',
						media_status: 'detached',
						media_status_at: null,
						container: 'running',
						last_error: null,
						healthy: false,
						notes: ['drive is detached: reconnect it']
					}
				],
				system: ['ripper manager is not running: enroll is unavailable']
			});
			await renderAndOpenTab('Drives');
			await waitFor(() => {
				expect(screen.getByText('Drive Diagnostics')).toBeInTheDocument();
			});
			await fireEvent.click(screen.getByText('Drive Diagnostics'));
			await fireEvent.click(screen.getByText('Run Check'));
			await waitFor(() => {
				expect(screen.getByText('ripper manager is not running: enroll is unavailable')).toBeInTheDocument();
			});
			expect(screen.getByText(/drive is detached: reconnect it/)).toBeInTheDocument();
			expect(screen.getByText('Issues Found')).toBeInTheDocument();
		});

		it('diagnostics panel trusts the backend verdict: informational notes on healthy drives are not issues', async () => {
			const base = {
				present: true,
				media_status: null,
				media_status_at: null,
				container: null,
				last_error: null,
				healthy: true,
				status: 'offline' as const
			};
			vi.mocked(fetchDriveDiagnostic).mockResolvedValueOnce({
				drives: [
					{
						...base,
						id: 'drv_port_ignored',
						lifecycle: 'ignored',
						identity_kind: 'port',
						device_path: '/dev/sr1',
						notes: ['ignored', 'no by-id link on the host: identified by port']
					},
					{
						...base,
						id: 'drv_new',
						lifecycle: 'detected',
						identity_kind: 'by_id',
						device_path: '/dev/sr3',
						notes: ['not enrolled: enroll it on the Drives page to rip with it']
					}
				],
				system: []
			});
			await renderAndOpenTab('Drives');
			await waitFor(() => {
				expect(screen.getByText('Drive Diagnostics')).toBeInTheDocument();
			});
			await fireEvent.click(screen.getByText('Drive Diagnostics'));
			await fireEvent.click(screen.getByText('Run Check'));
			await waitFor(() => {
				expect(screen.getByText('All OK')).toBeInTheDocument();
			});
			expect(screen.queryByText('Issues Found')).not.toBeInTheDocument();
			expect(screen.getByTestId('diag-drive-drv_new')).toHaveTextContent('not enrolled');
			expect(screen.getByTestId('diag-drive-drv_new')).toHaveAttribute('data-flagged', 'false');
		});

		it('diagnostics panel lists a healthy drive with its details and All OK', async () => {
			vi.mocked(fetchDriveDiagnostic).mockResolvedValueOnce({
				drives: [
					{
						id: 'drv_ok',
						lifecycle: 'enrolled',
						present: true,
						identity_kind: 'by_id',
						device_path: '/dev/sr2',
						status: 'online',
						media_status: 'tray_open',
						media_status_at: '2026-09-05T01:36:29Z',
						container: 'running',
						last_error: null,
						healthy: true,
						notes: []
					}
				],
				system: []
			});
			await renderAndOpenTab('Drives');
			await waitFor(() => {
				expect(screen.getByText('Drive Diagnostics')).toBeInTheDocument();
			});
			await fireEvent.click(screen.getByText('Drive Diagnostics'));
			await fireEvent.click(screen.getByText('Run Check'));
			await waitFor(() => {
				expect(screen.getByText('All OK')).toBeInTheDocument();
			});
			const row = screen.getByTestId('diag-drive-drv_ok');
			expect(row).toHaveTextContent('/dev/sr2');
			expect(row).toHaveTextContent('enrolled');
			expect(row).toHaveTextContent('connected');
			expect(row).toHaveTextContent('container: running');
			expect(row).toHaveTextContent('media: tray open');
			expect(row).toHaveTextContent('OK');
		});
	});

	// The Identity card's TVDB source needs TVDB's API key, which lives on the
	// Keys tab: the chip deep link and the way back must keep unsaved edits, and
	// a key saved on Keys must clear the chip on Identification.
	describe('Identification and Keys across tabs', () => {
		function withIdentitySchema() {
			vi.mocked(fetchSettings).mockResolvedValueOnce({
				config: {
					...mockConfig,
					...IDENTITY_DEFAULTS,
					episode_sources: ['tmdb', 'tvmaze'],
					provider_settings: { tvdb: { api_key: '' } }
				},
				schema: {
					groups: [
						{ name: 'Identification', fields: IDENTITY_METAS },
						{
							name: 'Keys',
							fields: [
								{
									key: 'provider_settings.tvdb.api_key',
									group: 'Keys',
									tier: 'secret',
									label: 'TVDB API key',
									help: '',
									type: 'string',
									editable: true,
									enum_values: null
								}
							]
						},
						...mockSchema.groups.slice(2)
					]
				},
				infra: { RAW_ROOT: '/raw' },
				arm_config: {},
				transcoder_config: null
			} as never);
		}
		const tab = (name: string) => screen.getByRole('tab', { name });
		const useTvdb = () => screen.getByRole('checkbox', { name: 'Use TVDB' }) as HTMLInputElement;
		const tvdbChip = () => screen.queryByRole('link', { name: /needs tvdb key/i });

		it('an unsaved Identity edit survives a trip to the Keys tab and back', async () => {
			withIdentitySchema();
			await renderAndWait();
			await fireEvent.click(tab('Identification'));
			await fireEvent.click(useTvdb());
			expect(useTvdb().checked).toBe(true);
			await fireEvent.click(tab('API Keys'));
			expect(tab('API Keys')).toHaveAttribute('aria-selected', 'true');
			expect(screen.getByLabelText(/^tvdb api key$/i)).toBeVisible();
			await fireEvent.click(tab('Identification'));
			expect(tab('Identification')).toHaveAttribute('aria-selected', 'true');
			expect(useTvdb().checked).toBe(true);
		});

		it('a key saved on the Keys tab clears the Needs key chip on Identification', async () => {
			const { saveArmConfig } = await import('$lib/api/settings');
			vi.mocked(saveArmConfig).mockClear();
			withIdentitySchema();
			await renderAndWait();
			await fireEvent.click(tab('Identification'));
			expect(tvdbChip()).toBeInTheDocument();
			await fireEvent.click(tab('API Keys'));
			await fireEvent.input(screen.getByLabelText(/^tvdb api key$/i), { target: { value: 'k-123' } });
			await fireEvent.click(screen.getByRole('button', { name: /^save/i }));
			await waitFor(() =>
				expect(vi.mocked(saveArmConfig)).toHaveBeenCalledWith({ provider_settings: { tvdb: { api_key: 'k-123' } } })
			);
			await fireEvent.click(tab('Identification'));
			expect(useTvdb()).toBeVisible();
			await waitFor(() => expect(tvdbChip()).not.toBeInTheDocument());
		});

		it('saving a key keeps the unsaved edits on the Identification tab', async () => {
			const { saveArmConfig } = await import('$lib/api/settings');
			vi.mocked(saveArmConfig).mockClear();
			withIdentitySchema();
			await renderAndWait();
			await fireEvent.click(tab('Identification'));
			await fireEvent.click(useTvdb());
			await fireEvent.click(tab('API Keys'));
			await fireEvent.input(screen.getByLabelText(/^tvdb api key$/i), { target: { value: 'k-123' } });
			await fireEvent.click(screen.getByRole('button', { name: /^save/i }));
			await waitFor(() =>
				expect(vi.mocked(saveArmConfig)).toHaveBeenCalledWith({ provider_settings: { tvdb: { api_key: 'k-123' } } })
			);
			await fireEvent.click(tab('Identification'));
			await waitFor(() => expect(tvdbChip()).not.toBeInTheDocument());
			expect(useTvdb().checked).toBe(true);
		});
	});

	describe('Sessions tab Defaults view', () => {
		it('saves auto-apply as soon as its switch flips, and keeps the value across a view switch', async () => {
			const { saveArmConfig } = await import('$lib/api/settings');
			vi.mocked(saveArmConfig).mockClear();
			setTranscoderEnabled(true);
			await renderAndOpenTab('Sessions');
			await fireEvent.click(await screen.findByRole('tab', { name: 'Defaults' }));
			const toggle = await screen.findByRole('switch', { name: /apply these defaults/i });
			expect(toggle).toHaveAttribute('aria-checked', 'false');
			await fireEvent.click(toggle);
			await waitFor(() => expect(vi.mocked(saveArmConfig)).toHaveBeenCalledWith({ auto_transcode_on_idle: true }));
			await fireEvent.click(screen.getByRole('tab', { name: /^sessions \d/i }));
			await fireEvent.click(screen.getByRole('tab', { name: 'Defaults' }));
			expect(await screen.findByRole('switch', { name: /apply these defaults/i })).toHaveAttribute(
				'aria-checked',
				'true'
			);
		});
	});

	describe('Sessions tab Defaults select', () => {
		it('saves an enum default as soon as it changes', async () => {
			const { saveArmConfig } = await import('$lib/api/settings');
			vi.mocked(saveArmConfig).mockClear();
			setTranscoderEnabled(true);
			await renderAndOpenTab('Sessions');
			await fireEvent.click(await screen.findByRole('tab', { name: 'Defaults' }));
			const select = await screen.findByRole('combobox', { name: /treat unidentified video discs as/i });
			await fireEvent.change(select, { target: { value: 'tv' } });
			await waitFor(() => expect(vi.mocked(saveArmConfig)).toHaveBeenCalledWith({ miss_media_type: 'tv' }));
		});
	});

	describe('Sessions tab links', () => {
		const session = (id: string, name: string) => ({
			id,
			name,
			media_type: 'movie',
			is_builtin: false,
			rip_preset_id: 'r1',
			transcode_preset_id: null,
			output_path_template: 'movies/{title}.{ext}',
			extras_templates: null,
			tick_one_version: true,
			overrides_json: null,
			remove_raw_on_complete: true,
			created_by_user_id: null,
			created_at: null,
			updated_at: null
		});

		beforeEach(async () => {
			const { fetchSessions } = await import('$lib/api/sessions');
			vi.mocked(fetchSessions).mockResolvedValue([session('s1', 'ses Alpha'), session('s2', 'ses Beta')] as never);
		});

		afterEach(async () => {
			const { fetchSessions } = await import('$lib/api/sessions');
			vi.mocked(fetchSessions).mockResolvedValue([]);
		});

		const closeEditor = () => fireEvent.click(screen.getByRole('button', { name: /^cancel$/i }));

		it('opens the session the address names when the page loads', async () => {
			window.location.hash = '#sessions/session=s1';
			renderComponent(SettingsPage);
			expect(await screen.findByDisplayValue('ses Alpha')).toBeInTheDocument();
		});

		it('opens a link that arrives while the Sessions tab is already open', async () => {
			window.location.hash = '#sessions';
			await renderAndWait();
			await screen.findByText('ses Alpha');
			window.location.hash = '#sessions/session=s1';
			expect(await screen.findByDisplayValue('ses Alpha')).toBeInTheDocument();
		});

		it('follows a second link once the first editor is closed', async () => {
			window.location.hash = '#sessions/session=s1';
			renderComponent(SettingsPage);
			await screen.findByDisplayValue('ses Alpha');
			await closeEditor();
			window.location.hash = '#sessions/session=s2';
			expect(await screen.findByDisplayValue('ses Beta')).toBeInTheDocument();
		});

		it('opens the list, not the editor, on coming back to Sessions by the tabs', async () => {
			window.location.hash = '#sessions/session=s1';
			renderComponent(SettingsPage);
			await screen.findByDisplayValue('ses Alpha');
			await closeEditor();
			await fireEvent.click(screen.getByRole('tab', { name: 'Users' }));
			await fireEvent.click(screen.getByRole('tab', { name: 'Sessions' }));
			expect(window.location.hash).toBe('#sessions');
			await screen.findByText('ses Alpha');
			// Long enough for the lists to load and a kept target to open its editor.
			await new Promise((r) => setTimeout(r, 300));
			expect(screen.queryByDisplayValue('ses Alpha')).toBeNull();
		});
	});

	describe('Sessions tab transcode profile editor', () => {
		const profile = {
			id: 't1',
			name: 'Movies',
			media_type: 'movie',
			is_builtin: false,
			tool: 'handbrake',
			preset_ref: 'H.264 MKV 1080p30',
			handbrake_settings: null,
			family_bases: null,
			behaviours: null,
			imported: false,
			issues: [],
			host_notes: [],
			container: 'mkv',
			encoder: 'any_h264',
			extra_args: null,
			created_by_user_id: null,
			created_at: null,
			updated_at: null
		};
		const deinterlaceField = {
			key: 'transcode_deinterlace',
			group: 'Transcoding',
			tier: 'operator',
			label: 'Deinterlacing',
			help: '',
			type: 'enum',
			editable: true,
			enum_values: ['auto', 'always', 'off'],
			enum_labels: { auto: 'Auto (Blu-ray off, other discs on)', always: 'Always', off: 'Off (the profile decides)' }
		};

		beforeEach(async () => {
			const { fetchTranscodePresets } = await import('$lib/api/transcode-presets');
			const { fetchHandbrakeSchema } = await import('$lib/api/handbrake-schema');
			vi.mocked(fetchTranscodePresets).mockResolvedValue([profile] as never);
			vi.mocked(fetchHandbrakeSchema).mockResolvedValue(slimSchema as never);
			handbrakeSchema.reset();
		});

		afterEach(async () => {
			const { fetchTranscodePresets } = await import('$lib/api/transcode-presets');
			const { fetchHandbrakeSchema } = await import('$lib/api/handbrake-schema');
			vi.mocked(fetchTranscodePresets).mockResolvedValue([]);
			vi.mocked(fetchHandbrakeSchema).mockRejectedValue(new Error('No HandBrake schema loaded yet'));
			handbrakeSchema.reset();
			stopEncoderEvents();
		});

		it('names the Settings value on the Inherit option of an automatic change', async () => {
			vi.mocked(fetchSettings).mockResolvedValueOnce({
				config: { ...mockConfig, transcode_deinterlace: 'off' },
				schema: {
					groups: mockSchema.groups.map((g) =>
						g.name === 'Transcoding' ? { ...g, fields: [...g.fields, deinterlaceField] } : g
					)
				},
				infra: { RAW_ROOT: '/raw' },
				arm_config: {},
				transcoder_config: null
			} as never);
			window.location.hash = '#sessions/transcode-preset=t1';
			renderComponent(SettingsPage);
			const select = await screen.findByLabelText('Deinterlacing');
			expect(within(select).getAllByRole('option')[0]).toHaveTextContent('Inherit (Off (the profile decides))');
		});
	});

	describe('Transcoding tab', () => {
		it('keeps the Transcoding tab visible even when the deployment is not transcode-capable', async () => {
			setTranscoderEnabled(false);
			await renderAndWait();
			expect(screen.getByRole('tab', { name: 'Transcoding' })).toBeInTheDocument();
		});

		it('capable: opens with the supported pill and the toggle, with the GPU card after the fields', async () => {
			setTranscoderEnabled(true);
			await renderAndOpenTab('Transcoding');
			await waitFor(() => {
				expect(screen.getByRole('checkbox', { name: /enable transcoding/i })).toBeInTheDocument();
			});
			const toggle = screen.getByRole('checkbox', { name: /enable transcoding/i });
			expect(toggle).not.toBeDisabled();
			const pill = screen.getByTestId('transcode-capability');
			expect(pill).toHaveTextContent('Transcoding supported');
			expect(pill.compareDocumentPosition(toggle) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
			// Auto-apply lives on Settings > Sessions > Defaults now.
			expect(screen.queryByRole('checkbox', { name: /apply these defaults/i })).not.toBeInTheDocument();
			await waitFor(() => {
				expect(screen.getByTestId('gpus-card')).toBeInTheDocument();
			});
			expect(fetchGpus).toHaveBeenCalled();
			// The GPU card sits above the Transcoding form's Save button.
			const save = screen.getByRole('button', { name: 'Save' });
			expect(
				screen.getByTestId('gpus-card').compareDocumentPosition(save) & Node.DOCUMENT_POSITION_FOLLOWING
			).toBeTruthy();
			// transcode_capable shows as the pill, never as a field row.
			expect(screen.queryByTestId('setting-transcode_capable')).not.toBeInTheDocument();
		});

		it('not capable: shows the unsupported pill and a locked transcode_enabled toggle with a hint, hides the GPU card', async () => {
			vi.mocked(fetchGpus).mockClear();
			setTranscoderEnabled(false);
			await renderAndOpenTab('Transcoding');
			await waitFor(() => {
				expect(
					screen.getByText('This deployment is ripper-only; transcoding cannot be enabled here.')
				).toBeInTheDocument();
			});
			// Locked OFF even though the backend column is true (fixture
			// default): the column is meaningless without capability.
			const locked = screen.getByRole('switch', { name: 'Enable transcoding' });
			expect(locked).toBeDisabled();
			expect(locked).toHaveAttribute('aria-checked', 'false');
			expect(screen.getByTestId('transcode-capability')).toHaveTextContent('Transcoding unsupported');
			expect(screen.queryByTestId('gpus-card')).not.toBeInTheDocument();
			expect(fetchGpus).not.toHaveBeenCalled();
		});

		it('saving the Transcoding form refreshes the app-wide runtime toggle (off, then back on)', async () => {
			const { saveArmConfig } = await import('$lib/api/settings');
			vi.mocked(saveArmConfig).mockClear();
			setTranscoderEnabled(true);
			setTranscodeRuntimeEnabled(true);
			await renderAndOpenTab('Transcoding');
			const toggle = await screen.findByRole('checkbox', { name: /enable transcoding/i });

			await fireEvent.click(toggle);
			await fireEvent.click(screen.getByRole('button', { name: /^save/i }));
			await waitFor(() => expect(vi.mocked(saveArmConfig)).toHaveBeenCalledWith({ transcode_enabled: false }));
			await waitFor(() => expect(get(transcodeRuntimeEnabled)).toBe(false));

			// Re-enable in the same visit: the form must diff against the saved
			// value (false), not the stale original (true), or nothing is sent.
			await fireEvent.click(screen.getByRole('checkbox', { name: /enable transcoding/i }));
			await fireEvent.click(screen.getByRole('button', { name: /^save/i }));
			await waitFor(() => expect(vi.mocked(saveArmConfig)).toHaveBeenLastCalledWith({ transcode_enabled: true }));
			await waitFor(() => expect(get(transcodeRuntimeEnabled)).toBe(true));
		});

		it('a Transcoding save without transcode_enabled leaves the runtime toggle alone', async () => {
			const { saveArmConfig } = await import('$lib/api/settings');
			vi.mocked(saveArmConfig).mockClear();
			setTranscoderEnabled(true);
			setTranscodeRuntimeEnabled(false);
			await renderAndOpenTab('Transcoding');
			await fireEvent.input(await screen.findByRole('spinbutton', { name: /max parallel transcodes/i }), {
				target: { value: '3' }
			});
			await fireEvent.click(screen.getByRole('button', { name: /^save/i }));
			await waitFor(() => expect(vi.mocked(saveArmConfig)).toHaveBeenCalledWith({ max_parallel_transcodes: 3 }));
			expect(get(transcodeRuntimeEnabled)).toBe(false);
		});
	});
});
