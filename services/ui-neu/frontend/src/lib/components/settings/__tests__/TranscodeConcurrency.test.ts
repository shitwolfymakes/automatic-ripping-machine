// Open arms the coverage tool reports that are Svelte's, not the component's:
// in TranscodeConcurrency.svelte, `{lanes.sum}` (70:67) and `{lanes.ceiling}`
// (70:86) in the total each compile to `(...) ?? ''`, and both are numbers.
// GpuLane's and ConcurrencyLane's arms are named in their own test files.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor, within } from '$lib/testing/render';
import type { GpuView, SettingsGroup } from '$lib/types/api.gen';
import { ApiError } from '$lib/api/client';
import { setTranscoderEnabled } from '$lib/stores/config';
import { applyLogin, initAuth, logoutLocal } from '$lib/stores/auth';
import { setToken } from '$lib/api/client';

// Settings > Transcoding's concurrency section, rendered through the tab that
// wires it: the GPU list above it, the form's config fields in its lanes.

const mockFetchGpus = vi.fn();
const mockUpdateGpu = vi.fn();
vi.mock('$lib/api/gpus', () => ({
	fetchGpus: (...a: unknown[]) => mockFetchGpus(...a),
	updateGpu: (...a: unknown[]) => mockUpdateGpu(...a),
	deleteGpu: vi.fn(),
	probeGpu: vi.fn(),
	probeAllGpus: vi.fn()
}));
vi.mock('$lib/api/settings', () => ({
	fetchSettings: vi.fn(),
	saveArmConfig: vi.fn(() => Promise.resolve({ success: true }))
}));
vi.mock('$lib/stores/encoders.svelte', () => ({ encodersStore: { refresh: vi.fn() } }));
vi.mock('$lib/api/ws', () => ({ wsClient: { start: vi.fn(), subscribe: vi.fn(() => () => {}) } }));

import TranscodingSettings from '../TranscodingSettings.svelte';
import { saveArmConfig } from '$lib/api/settings';

const field = (key: string, label: string, type = 'int') => ({
	key,
	group: 'Transcoding',
	tier: 'operator',
	label,
	help: `${label} backend help`,
	type,
	editable: true,
	enum_values: null
});

const GROUP = {
	name: 'Transcoding',
	fields: [
		field('transcode_enabled', 'Enable transcoding', 'bool'),
		field('max_parallel_transcodes', 'Max parallel transcodes'),
		field('max_parallel_cpu_transcodes', 'Max parallel CPU encodes'),
		field('max_parallel_audio_transcodes', 'Max parallel audio encodes')
	]
} as SettingsGroup;

const CONFIG = {
	transcode_enabled: true,
	max_parallel_transcodes: 16,
	max_parallel_cpu_transcodes: 2,
	max_parallel_audio_transcodes: 8
};

const gpu = (id: string, device: string, enabled: boolean, limit: number): GpuView => ({
	id,
	vendor: 'nvenc',
	device_path: device,
	encoder_kinds: ['h264', 'h265'],
	enabled,
	max_concurrent_tasks: limit,
	active_task_ids: [],
	probe_error: null
});

const GPUS = [
	gpu('gpu_0', '/dev/nvidia0', true, 2),
	gpu('gpu_1', '/dev/nvidia1', true, 2),
	gpu('gpu_2', '/dev/dri/renderD128', false, 5)
];

const signInAdmin = () =>
	applyLogin({ access_token: 'tok', expires_at: '', password_must_change: false, role: 'admin' });

async function render(group: SettingsGroup = GROUP, config: Record<string, unknown> = CONFIG) {
	setTranscoderEnabled(true);
	renderComponent(TranscodingSettings, { props: { group, config, onsaved: vi.fn() } });
	const section = await screen.findByTestId('transcode-concurrency');
	await waitFor(() => expect(within(section).queryByText('Loading cards...')).toBeNull());
	return section;
}

afterEach(() => {
	cleanup();
	setTranscoderEnabled(false);
	logoutLocal();
	vi.clearAllMocks();
});

describe('Transcode concurrency section', () => {
	beforeEach(signInAdmin);

	it('sits under the Transcode GPUs list, headed Transcode concurrency', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		const gpus = screen.getByTestId('gpus-card');
		expect(gpus.compareDocumentPosition(section) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
		expect(screen.getByRole('heading', { name: 'Transcode concurrency' })).toBeInTheDocument();
	});

	it('lists only the enabled cards in the GPU lane and leaves a disabled card out of every total', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		const lane = within(section).getByTestId('concurrency-lane-gpu');
		expect(within(lane).getByTestId('concurrency-card-gpu_0')).toBeInTheDocument();
		expect(within(lane).getByTestId('concurrency-card-gpu_1')).toBeInTheDocument();
		expect(within(lane).queryByTestId('concurrency-card-gpu_2')).toBeNull();
		expect(lane).not.toHaveTextContent('Disabled');
		expect(lane).toHaveTextContent('2 of 3 cards enabled, 4 encodes at once');
		expect(within(section).getByTestId('concurrency-total')).toHaveTextContent('14 of 16');
		expect(within(section).getByRole('img')).toHaveAccessibleName(
			'GPU video 4, CPU video 2, audio 8, unused 2, ceiling 16'
		);
		// The disabled card stays in the GPU list above, where it can be re-enabled.
		expect(screen.getByTestId('gpu-row-gpu_2')).toBeInTheDocument();
	});

	it('paints the GPU lane, its bar segment and legend chip in the transcoding purple', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		const purple = 'var(--color-status-transcoding)';
		expect(within(section).getByTestId('concurrency-lane-gpu').style.getPropertyValue('--lane-color')).toBe(purple);
		const segments = section.querySelectorAll<HTMLElement>('[data-segment="gpu"]');
		expect(segments).toHaveLength(2);
		segments.forEach((el) => expect(el.style.getPropertyValue('--segment-color')).toBe(purple));
	});

	it('moves each card limit here as a number input: a committed edit saves through the GPU API and updates the totals', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		mockUpdateGpu.mockResolvedValue({ ...GPUS[0], max_concurrent_tasks: 3 });
		const section = await render();
		expect(screen.queryByRole('button', { name: /Edit Max concurrent/ })).toBeNull();
		expect(within(section).queryByRole('button', { name: /Edit Encodes at once/ })).toBeNull();
		const input = within(section).getByRole('spinbutton', { name: 'Encodes at once for NVENC /dev/nvidia0' });
		// The same control as the CPU and audio limits.
		expect(input).toHaveClass('field-control', 'field-control-number');
		expect(input).toHaveAttribute('min', '1');
		expect(input).toHaveValue(2);
		await fireEvent.input(input, { target: { value: '3' } });
		expect(mockUpdateGpu).not.toHaveBeenCalled();
		await fireEvent.change(input, { target: { value: '3' } });
		await waitFor(() => expect(mockUpdateGpu).toHaveBeenCalledWith('gpu_0', { max_concurrent_tasks: 3 }));
		await waitFor(() => expect(within(section).getByTestId('concurrency-total')).toHaveTextContent('15 of 16'));
		expect(saveArmConfig).not.toHaveBeenCalled();
	});

	it('commits a card limit on Enter by leaving the input', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		const input = within(section).getByRole('spinbutton', { name: 'Encodes at once for NVENC /dev/nvidia0' });
		input.focus();
		await fireEvent.keyDown(input, { key: 'Enter' });
		expect(document.activeElement).not.toBe(input);
		input.focus();
		await fireEvent.keyDown(input, { key: 'ArrowUp' });
		expect(document.activeElement).toBe(input);
	});

	it('editing one card limit leaves the other card as it was', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		mockUpdateGpu.mockResolvedValue({ ...GPUS[0], max_concurrent_tasks: 3 });
		const section = await render();
		const first = within(section).getByRole('spinbutton', { name: 'Encodes at once for NVENC /dev/nvidia0' });
		await fireEvent.change(first, { target: { value: '3' } });
		await waitFor(() => expect(within(section).getByTestId('concurrency-total')).toHaveTextContent('15 of 16'));
		expect(first).toHaveValue(3);
		expect(within(section).getByRole('spinbutton', { name: 'Encodes at once for NVENC /dev/nvidia1' })).toHaveValue(2);
	});

	it.each(['0', '1.5'])('refuses a card limit of %s without calling the API', async (value) => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		const input = within(section).getByRole('spinbutton', { name: 'Encodes at once for NVENC /dev/nvidia0' });
		await fireEvent.change(input, { target: { value } });
		expect(await within(section).findByText('Enter a whole number of 1 or more.')).toBeInTheDocument();
		expect(input).toHaveAttribute('aria-invalid', 'true');
		expect(input).toHaveAccessibleDescription('Enter a whole number of 1 or more.');
		expect(mockUpdateGpu).not.toHaveBeenCalled();
	});

	it("shows the server's refusal of a card limit inline, and clears it on the next good save", async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		mockUpdateGpu.mockRejectedValueOnce(new ApiError(422, 'max_concurrent_tasks must be at least 1', {}));
		mockUpdateGpu.mockResolvedValueOnce({ ...GPUS[0], max_concurrent_tasks: 4 });
		const section = await render();
		const input = within(section).getByRole('spinbutton', { name: 'Encodes at once for NVENC /dev/nvidia0' });
		await fireEvent.change(input, { target: { value: '4' } });
		expect(await within(section).findByText('max_concurrent_tasks must be at least 1')).toBeInTheDocument();
		await fireEvent.change(input, { target: { value: '4' } });
		await waitFor(() => expect(within(section).queryByText('max_concurrent_tasks must be at least 1')).toBeNull());
		expect(input).not.toHaveAttribute('aria-invalid', 'true');
	});

	it('lets a signed-in admin edit card limits, like the CPU and audio limits beside them', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		expect(within(section).getByRole('spinbutton', { name: 'Encodes at once for NVENC /dev/nvidia0' })).toBeEnabled();
		expect(within(section).getByRole('spinbutton', { name: 'CPU video encodes' })).toBeEnabled();
	});

	it('lets a signed-in session whose stored role is missing edit card limits, as the rest of Settings does', async () => {
		// A session from before the role was stored: a token, no arm_role.
		logoutLocal();
		setToken('tok');
		initAuth();
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		expect(within(section).getByRole('spinbutton', { name: 'Encodes at once for NVENC /dev/nvidia0' })).toBeEnabled();
	});

	it('shows card limits read-only to a guest', async () => {
		logoutLocal();
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		const input = within(section).getByRole('spinbutton', { name: 'Encodes at once for NVENC /dev/nvidia0' });
		expect(input).toBeDisabled();
		expect(input).toHaveValue(2);
	});

	it("heads the GPU and concurrency panels with the same section title as the form's cards", async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		expect(section).toHaveClass('panel');
		expect(within(section).getByRole('heading', { name: 'Transcode concurrency' })).toHaveClass('section-title');
		expect(within(screen.getByTestId('gpus-card')).getByRole('heading', { name: 'Transcode GPUs' })).toHaveClass(
			'section-title'
		);
		const formCard = screen.getAllByTestId('settings-section')[0];
		expect(within(formCard).getByRole('heading', { level: 3 })).toHaveClass('section-title');
		// A panel of its own, not one of the form's section cards.
		expect(section.closest('[data-testid="settings-section"]')).toBeNull();
	});

	it('puts the ceiling beside the bar as its label, a large number input and its help, with no lane frame', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		expect(within(section).queryByTestId('concurrency-lane-ceiling')).toBeNull();
		const ceiling = within(section).getByTestId('concurrency-ceiling');
		const label = within(ceiling).getByText('Max parallel transcodes');
		expect(label.tagName).toBe('LABEL');
		const input = within(ceiling).getByRole('spinbutton', { name: 'Max parallel transcodes' });
		expect(label).toHaveAttribute('for', input.id);
		expect(input).toHaveClass('field-control', 'field-control-number');
		const help = within(ceiling).getByText('Max parallel transcodes backend help');
		expect(label.compareDocumentPosition(input) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
		expect(input.compareDocumentPosition(help) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
		const bar = within(section).getByTestId('concurrency-total');
		expect(ceiling.compareDocumentPosition(bar) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
	});

	it('keeps each lane limit on the right of its title and help', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		const cpu = within(section).getByTestId('concurrency-lane-cpu');
		const cpuHead = cpu.querySelector('.concurrency-lane-head') as HTMLElement;
		expect(within(cpuHead).queryByRole('spinbutton')).toBeNull();
		const cpuControl = cpu.querySelector('.concurrency-lane-control') as HTMLElement;
		expect(within(cpuControl).getByRole('spinbutton', { name: 'CPU video encodes' })).toBeInTheDocument();
	});

	it("boxes each enabled card at the lane's full width, under its title: the card's name and path, then its limit", async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		const lane = within(section).getByTestId('concurrency-lane-gpu');
		const card = within(lane).getByTestId('concurrency-card-gpu_0');
		expect(card.closest('.concurrency-lane-head')).toBeNull();
		const box = card.querySelector('.gpu-lane-card') as HTMLElement;
		expect(box).toHaveClass('panel-section');
		expect(within(box).getByText('NVENC')).toBeInTheDocument();
		expect(within(box).getByText('/dev/nvidia0')).toBeInTheDocument();
		// The card's state, chips and controls stay in the Transcode GPUs list.
		expect(box.querySelector('.status-dot')).toBeNull();
		expect(within(box).queryByRole('button')).toBeNull();
		expect(within(box).getByText('Encodes at once')).toBeInTheDocument();
		// The CPU and audio lanes have no cards, so no body.
		expect(within(section).getByTestId('concurrency-lane-cpu').querySelector('.concurrency-lane-body')).toBeNull();
	});

	it('names each config limit by its lane title, with the title shown once and no second label', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		const cpuLane = within(section).getByTestId('concurrency-lane-cpu');
		expect(within(cpuLane).getByRole('spinbutton', { name: 'CPU video encodes' })).toBeInTheDocument();
		expect(within(cpuLane).queryByText('Max parallel CPU encodes')).toBeNull();
		expect(within(section).getAllByText('Max parallel transcodes')).toHaveLength(1);
	});

	it('says the lanes are still under the maximum when they add up to less', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		const note = within(section).getByText('You are still under the maximum.');
		// A plain note, not a box: only the over case asks for attention.
		expect(note).toHaveClass('field-help');
		expect(note).not.toHaveClass('alert');
		expect(within(section).queryByText(/more than the ceiling/)).toBeNull();
	});

	it('warns that the ceiling decides once an edit takes the lanes over it, before any save', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		await fireEvent.input(within(section).getByLabelText('CPU video encodes'), { target: { value: '5' } });
		const warning = (await within(section).findByText(/The lanes add up to more than the ceiling/)).closest('.alert')!;
		expect(warning).toHaveClass('alert', 'alert-warning');
		expect(warning.querySelector('svg')).toHaveAttribute('data-icon', 'warning');
		expect(within(section).getByTestId('concurrency-total')).toHaveTextContent('17 of 16');
		expect(within(section).queryByText('You are still under the maximum.')).toBeNull();
	});

	it('shows neither note when the lanes add up to the ceiling', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render(GROUP, { ...CONFIG, max_parallel_transcodes: 14 });
		expect(within(section).queryByText(/The lanes add up to/)).toBeNull();
	});

	it('puts the ceiling, CPU and audio fields in their places, each described by its own backend help', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		const ceiling = within(section).getByLabelText('Max parallel transcodes');
		expect(ceiling).toHaveAccessibleDescription('Max parallel transcodes backend help');
		const cpu = within(within(section).getByTestId('concurrency-lane-cpu')).getByLabelText('CPU video encodes');
		expect(cpu).toHaveAccessibleDescription('Max parallel CPU encodes backend help');
		const audio = within(within(section).getByTestId('concurrency-lane-audio')).getByLabelText('Audio encodes');
		expect(audio).toHaveAccessibleDescription('Max parallel audio encodes backend help');
		// Each help is shown once.
		expect(within(section).getAllByText('Max parallel CPU encodes backend help')).toHaveLength(1);
	});

	it('points the GPU lane at the Transcode GPUs card above it, with no link', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		const gpuLane = within(section).getByTestId('concurrency-lane-gpu');
		expect(gpuLane).toHaveTextContent('One limit per card. Enable and disable cards above.');
		expect(within(gpuLane).queryByRole('link')).toBeNull();
	});

	it('captions the CPU and audio limits "Encodes at once", like each GPU card', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		for (const lane of ['cpu', 'audio']) {
			expect(
				within(within(section).getByTestId(`concurrency-lane-${lane}`)).getByText('Encodes at once')
			).toBeInTheDocument();
		}
	});

	it('says the cards are loading until the GPU list arrives', async () => {
		let resolve: (v: GpuView[]) => void = () => {};
		mockFetchGpus.mockReturnValue(new Promise((r) => (resolve = r)));
		setTranscoderEnabled(true);
		renderComponent(TranscodingSettings, { props: { group: GROUP, config: CONFIG, onsaved: vi.fn() } });
		const section = await screen.findByTestId('transcode-concurrency');
		expect(within(section).getByText('Loading cards...')).toBeInTheDocument();
		resolve(GPUS);
		await waitFor(() => expect(within(section).queryByText('Loading cards...')).toBeNull());
	});

	it('renders the lanes without the fields a group lacks', async () => {
		mockFetchGpus.mockResolvedValue([]);
		const only = { ...GROUP, fields: GROUP.fields.slice(0, 2) } as SettingsGroup;
		const section = await render(only);
		expect(within(section).getByLabelText('Max parallel transcodes')).toBeInTheDocument();
		expect(within(section).queryByLabelText('CPU video encodes')).toBeNull();
		expect(within(section).queryByLabelText('Audio encodes')).toBeNull();
		expect(within(section).getByTestId('concurrency-lane-gpu')).toHaveTextContent('0 of 0 cards enabled');
	});

	it('renders the lanes without a ceiling field when the group lacks one', async () => {
		mockFetchGpus.mockResolvedValue([]);
		const noCeiling = {
			...GROUP,
			fields: GROUP.fields.filter((f) => f.key !== 'max_parallel_transcodes')
		} as SettingsGroup;
		const section = await render(noCeiling);
		expect(within(section).queryByLabelText('Max parallel transcodes')).toBeNull();
		expect(within(section).getByLabelText('CPU video encodes')).toBeInTheDocument();
	});
});
