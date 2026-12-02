import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor, within } from '$lib/testing/render';
import { writable } from 'svelte/store';
import type { GpuView, SettingsGroup } from '$lib/types/api.gen';
import { ApiError } from '$lib/api/client';
import { setTranscoderEnabled } from '$lib/stores/config';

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
const admin = writable(true);
vi.mock('$lib/stores/auth', () => ({ isAdmin: { subscribe: (fn: (v: boolean) => void) => admin.subscribe(fn) } }));
vi.mock('$lib/stores/encoders.svelte', () => ({ encodersStore: { refresh: vi.fn() } }));
vi.mock('$lib/api/ws', () => ({ wsClient: { start: vi.fn(), subscribe: vi.fn(() => () => {}) } }));

import TranscodingSettings from '../TranscodingSettings.svelte';
import { saveArmConfig } from '$lib/api/settings';
import { fieldFromHash, tabFromHash } from '$lib/settings/tabs';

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
	admin.set(true);
	vi.clearAllMocks();
});

describe('Transcode concurrency section', () => {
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

	it('moves each card limit here: editing it saves through the GPU API and updates the totals', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		mockUpdateGpu.mockResolvedValue({ ...GPUS[0], max_concurrent_tasks: 3 });
		const section = await render();
		expect(screen.queryByRole('button', { name: /Edit Max concurrent/ })).toBeNull();
		await fireEvent.click(within(section).getByRole('button', { name: 'Edit Encodes at once for NVENC /dev/nvidia0' }));
		const input = within(section).getByLabelText('Encodes at once for NVENC /dev/nvidia0');
		expect(input).toHaveAttribute('min', '1');
		await fireEvent.input(input, { target: { value: '3' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		await waitFor(() => expect(mockUpdateGpu).toHaveBeenCalledWith('gpu_0', { max_concurrent_tasks: 3 }));
		await waitFor(() => expect(within(section).getByTestId('concurrency-total')).toHaveTextContent('15 of 16'));
		expect(saveArmConfig).not.toHaveBeenCalled();
	});

	it('editing one card limit leaves the other card as it was', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		mockUpdateGpu.mockResolvedValue({ ...GPUS[0], max_concurrent_tasks: 3 });
		const section = await render();
		await fireEvent.click(within(section).getByRole('button', { name: 'Edit Encodes at once for NVENC /dev/nvidia0' }));
		const input = within(section).getByLabelText('Encodes at once for NVENC /dev/nvidia0');
		await fireEvent.input(input, { target: { value: '3' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		await waitFor(() =>
			expect(
				within(section).getByRole('button', { name: 'Edit Encodes at once for NVENC /dev/nvidia0' })
			).toHaveTextContent('3')
		);
		expect(
			within(section).getByRole('button', { name: 'Edit Encodes at once for NVENC /dev/nvidia1' })
		).toHaveTextContent('2');
	});

	it.each(['0', '1.5'])('refuses a card limit of %s without calling the API', async (value) => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		await fireEvent.click(within(section).getByRole('button', { name: 'Edit Encodes at once for NVENC /dev/nvidia0' }));
		const input = within(section).getByLabelText('Encodes at once for NVENC /dev/nvidia0');
		await fireEvent.input(input, { target: { value } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		expect(await within(section).findByText('Enter a whole number of 1 or more.')).toBeInTheDocument();
		expect(mockUpdateGpu).not.toHaveBeenCalled();
	});

	it("shows the server's refusal of a card limit inline", async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		mockUpdateGpu.mockRejectedValue(new ApiError(422, 'max_concurrent_tasks must be at least 1', {}));
		const section = await render();
		await fireEvent.click(within(section).getByRole('button', { name: 'Edit Encodes at once for NVENC /dev/nvidia0' }));
		const input = within(section).getByLabelText('Encodes at once for NVENC /dev/nvidia0');
		await fireEvent.input(input, { target: { value: '4' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		expect(await within(section).findByText('max_concurrent_tasks must be at least 1')).toBeInTheDocument();
	});

	it('shows card limits read-only to a non-admin', async () => {
		admin.set(false);
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		expect(within(section).queryByRole('button', { name: /Edit Encodes at once/ })).toBeNull();
		expect(within(section).getByTestId('concurrency-card-gpu_0')).toHaveTextContent('2');
	});

	it('says the ceiling is never reached when the lanes add up to less', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		expect(within(section).getByText(/The lanes add up to less than the ceiling/)).toHaveClass('alert');
		expect(within(section).queryByText(/more than the ceiling/)).toBeNull();
	});

	it('warns that the ceiling decides once an edit takes the lanes over it, before any save', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		await fireEvent.input(within(section).getByLabelText('Max parallel CPU encodes'), { target: { value: '5' } });
		const warning = await within(section).findByText(/The lanes add up to more than the ceiling/);
		expect(warning).toHaveClass('alert', 'alert-warning');
		expect(within(section).getByTestId('concurrency-total')).toHaveTextContent('17 of 16');
		expect(within(section).queryByText(/less than the ceiling/)).toBeNull();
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
		const cpu = within(within(section).getByTestId('concurrency-lane-cpu')).getByLabelText('Max parallel CPU encodes');
		expect(cpu).toHaveAccessibleDescription('Max parallel CPU encodes backend help');
		const audio = within(within(section).getByTestId('concurrency-lane-audio')).getByLabelText(
			'Max parallel audio encodes'
		);
		expect(audio).toHaveAccessibleDescription('Max parallel audio encodes backend help');
		// Each help is shown once.
		expect(within(section).getAllByText('Max parallel CPU encodes backend help')).toHaveLength(1);
	});

	it('links the GPU lane to the Transcode GPUs list, a deep link the settings page resolves to the GPU card', async () => {
		mockFetchGpus.mockResolvedValue(GPUS);
		const section = await render();
		const href = within(section).getByRole('link', { name: 'Transcode GPUs' }).getAttribute('href') ?? '';
		expect(href).toBe('#transcoding/gpus');
		// The settings page opens the hash's tab, then scrolls to `setting-<field>`.
		expect(tabFromHash(href)).toBe('transcoding');
		expect(document.getElementById(`setting-${fieldFromHash(href)}`)).toBe(screen.getByTestId('gpus-card'));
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
		expect(within(section).queryByLabelText('Max parallel CPU encodes')).toBeNull();
		expect(within(section).queryByLabelText('Max parallel audio encodes')).toBeNull();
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
		expect(within(section).getByLabelText('Max parallel CPU encodes')).toBeInTheDocument();
	});
});
