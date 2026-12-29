import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor, within } from '$lib/testing/render';
import TranscodingSettings from '../TranscodingSettings.svelte';
import { saveArmConfig } from '$lib/api/settings';
import { setTranscoderEnabled } from '$lib/stores/config';
import type { GpuView, SettingsGroup } from '$lib/types/api.gen';
import { fetchGpus } from '$lib/api/gpus';

vi.mock('$lib/api/settings', () => ({
	fetchSettings: vi.fn(),
	saveArmConfig: vi.fn(() => Promise.resolve({ success: true }))
}));

vi.mock('$lib/api/gpus', () => ({
	fetchGpus: vi.fn(() => Promise.resolve([])),
	updateGpu: vi.fn(),
	deleteGpu: vi.fn()
}));

const HINT = 'This deployment is ripper-only; transcoding cannot be enabled here.';

const field = (key: string, label: string, type: string, editable = true) => ({
	key,
	group: 'Transcoding',
	tier: editable ? 'operator' : 'infra',
	label,
	help: '',
	type,
	editable,
	enum_values: null
});

const enumField = (key: string, label: string, values: string[], labels: Record<string, string>) => ({
	...field(key, label, 'enum'),
	enum_values: values,
	enum_labels: labels
});

const GROUP = {
	name: 'Transcoding',
	fields: [
		field('transcode_enabled', 'Enable transcoding', 'bool'),
		field('transcode_capable', 'Transcode capable', 'bool', false),
		field('max_parallel_transcodes', 'Max parallel transcodes', 'int'),
		enumField('transcode_deinterlace', 'Deinterlacing', ['auto', 'always', 'off'], {
			auto: 'Automatic',
			always: 'Always',
			off: 'Off'
		}),
		enumField('transcode_hw_decode', 'Hardware decoding', ['auto', 'off'], { auto: 'Automatic', off: 'Off' })
	]
} as SettingsGroup;

const CONFIG = {
	transcode_enabled: true,
	transcode_capable: true,
	max_parallel_transcodes: 1,
	transcode_deinterlace: 'auto',
	transcode_hw_decode: 'off'
};

function render(group: SettingsGroup | undefined, onsaved = vi.fn()) {
	renderComponent(TranscodingSettings, { props: { group, config: CONFIG, onsaved } });
	return onsaved;
}

afterEach(() => {
	cleanup();
	setTranscoderEnabled(false);
	vi.clearAllMocks();
});

describe('TranscodingSettings', () => {
	it('opens with the language fields in the group', () => {
		// The form fills its values just after the first render, so every field type first renders without one.
		setTranscoderEnabled(true);
		const group = {
			...GROUP,
			fields: [...GROUP.fields, field('audio_languages', 'Audio languages', 'languages')]
		} as SettingsGroup;
		renderComponent(TranscodingSettings, {
			props: { group, config: { ...CONFIG, audio_languages: ['eng'] }, onsaved: vi.fn() }
		});
		expect(within(screen.getByTestId('setting-audio_languages')).getByText(/English/)).toBeInTheDocument();
	});

	it('opens with the supported pill, then the toggle, then the GPU card, then the concurrency limits', async () => {
		setTranscoderEnabled(true);
		render(GROUP);
		const pill = await screen.findByTestId('transcode-capability');
		const toggle = await screen.findByRole('checkbox', { name: 'Enable transcoding' });
		const gpus = await screen.findByTestId('gpus-card');
		const limit = screen.getByText('Max parallel transcodes');
		expect(pill).toHaveTextContent('Transcoding supported');
		expect(pill.compareDocumentPosition(toggle) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
		expect(toggle.compareDocumentPosition(gpus) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
		expect(gpus.compareDocumentPosition(limit) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
		expect(screen.queryByText('Transcode capable')).toBeNull();
		expect(screen.queryByText(HINT)).toBeNull();
	});

	it('renders Deinterlacing and Hardware decoding as selects from the config metadata', async () => {
		setTranscoderEnabled(true);
		render(GROUP);
		const deinterlace = await screen.findByLabelText('Deinterlacing');
		const hwDecode = await screen.findByLabelText('Hardware decoding');
		expect(deinterlace.tagName).toBe('SELECT');
		expect(deinterlace).toHaveValue('auto');
		expect(within(deinterlace).getByRole('option', { name: 'Always' })).toBeInTheDocument();
		expect(hwDecode).toHaveValue('off');
		expect(within(hwDecode).getAllByRole('option')).toHaveLength(2);
	});

	it('shows No GPU enabled under the supported status when the GPU list has none enabled', async () => {
		setTranscoderEnabled(true);
		render(GROUP);
		const status = await screen.findByTestId('transcode-capability');
		await waitFor(() => expect(status).toHaveTextContent('No GPU enabled'));
		expect(status).toHaveTextContent('CPU encoding enabled');
	});

	it('shows no CPU line once the GPU list has an enabled GPU', async () => {
		vi.mocked(fetchGpus).mockResolvedValueOnce([
			{ id: 'gpu_1', vendor: 'qsv', device_path: '/dev/dri/renderD128', enabled: true } as GpuView
		]);
		setTranscoderEnabled(true);
		render(GROUP);
		await screen.findByTestId('gpu-row-gpu_1');
		expect(screen.getByTestId('transcode-capability')).not.toHaveTextContent('No GPU enabled');
	});

	it('still shows the GPU card when the group has no concurrency fields', async () => {
		setTranscoderEnabled(true);
		render({ ...GROUP, fields: GROUP.fields.slice(0, 2) } as SettingsGroup);
		expect(await screen.findByTestId('gpus-card')).toBeInTheDocument();
		expect(screen.queryByTestId('transcode-concurrency')).toBeNull();
	});

	it('shows the locked toggle on a capable deployment with no group', () => {
		setTranscoderEnabled(true);
		render(undefined);
		expect(screen.getByTestId('setting-transcode_enabled')).toBeInTheDocument();
		expect(screen.getByText(HINT)).toBeInTheDocument();
		expect(screen.queryByTestId('gpus-card')).toBeNull();
	});

	it('shows the locked toggle, off and disabled, with the hint on a ripper-only deployment', () => {
		setTranscoderEnabled(false);
		render(GROUP);
		const toggle = screen.getByRole('switch', { name: 'Enable transcoding' });
		expect(toggle).toBeDisabled();
		expect(toggle).toHaveAttribute('aria-checked', 'false');
		expect(screen.getByText(HINT)).toBeInTheDocument();
		expect(screen.queryByTestId('gpus-card')).toBeNull();
		const pill = screen.getByTestId('transcode-capability');
		expect(pill).toHaveTextContent('Transcoding unsupported');
		expect(pill.compareDocumentPosition(toggle) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
	});

	it('calls onsaved with the saved values when the form saves', async () => {
		setTranscoderEnabled(true);
		const onsaved = render(GROUP);
		await fireEvent.click(await screen.findByRole('checkbox', { name: 'Enable transcoding' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
		await waitFor(() => expect(onsaved).toHaveBeenCalledWith({ transcode_enabled: false }));
		expect(saveArmConfig).toHaveBeenCalledWith({ transcode_enabled: false });
	});

	it('labels the locked toggle and links it to the transcode settings help', () => {
		setTranscoderEnabled(false);
		render(GROUP);
		expect(screen.getByRole('switch', { name: 'Enable transcoding' })).toHaveAttribute('id', 'transcode-enabled');
		expect(screen.getByRole('link', { name: 'Docs for Enable transcoding (opens in a new tab)' })).toHaveAttribute(
			'href',
			'/help/guide/configuring-arm#rip--transcode-behaviour'
		);
	});

	it('points its label at the locked switch, and clicking the label leaves the switch off', async () => {
		setTranscoderEnabled(false);
		render(GROUP);
		const label = document.querySelector('label[for="transcode-enabled"]') as HTMLLabelElement;
		const toggle = screen.getByRole('switch', { name: 'Enable transcoding' });
		expect(label.control).toBe(toggle);
		await fireEvent.click(label);
		expect(toggle).toHaveAttribute('aria-checked', 'false');
		expect(saveArmConfig).not.toHaveBeenCalled();
	});
});

describe('TranscodingSettings: Performance', () => {
	const STAGES_GROUP = {
		...GROUP,
		fields: [...GROUP.fields, field('max_parallel_stages', 'Max parallel stage copies', 'int')]
	} as SettingsGroup;
	const OFF_NOTE = /Staging is inside raw, so each stage is an instant hard link/;

	function renderStages(stagesCopy: boolean) {
		setTranscoderEnabled(true);
		renderComponent(TranscodingSettings, {
			props: {
				group: STAGES_GROUP,
				config: { ...CONFIG, max_parallel_stages: 2, stages_copy: stagesCopy },
				onsaved: vi.fn()
			}
		});
	}

	it('puts the stage-copies limit under its own Performance heading', async () => {
		renderStages(true);
		const heading = await screen.findByRole('heading', { name: 'Performance' });
		const section = heading.closest('[data-testid="settings-section"]') as HTMLElement;
		expect(section).toContainElement(screen.getByLabelText('Max parallel stage copies'));
	});

	it('leaves the limit editable, with no note, when stages are real copies', async () => {
		renderStages(true);
		expect(await screen.findByLabelText('Max parallel stage copies')).toBeEnabled();
		expect(screen.queryByText(OFF_NOTE)).toBeNull();
	});

	it('disables the limit and says why while staging is inside raw', async () => {
		renderStages(false);
		expect(await screen.findByLabelText('Max parallel stage copies')).toBeDisabled();
		expect(screen.getByText(OFF_NOTE)).toBeInTheDocument();
		// The other sections stay editable.
		expect(screen.getByLabelText('Max parallel transcodes')).toBeEnabled();
	});
});
