import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor, within } from '$lib/testing/render';
import { readable } from 'svelte/store';
import type { GpuView, SetupView } from '$lib/types/api.gen';
import { setTranscoderEnabled } from '$lib/stores/config';

// The setup walkthrough's Transcoding step with the real GPU card and GPU
// lane: the lane under the card sets each enabled card's limit.

const mockFetchGpus = vi.fn();
const mockUpdateGpu = vi.fn();
vi.mock('$lib/api/gpus', () => ({
	fetchGpus: (...a: unknown[]) => mockFetchGpus(...a),
	updateGpu: (...a: unknown[]) => mockUpdateGpu(...a),
	deleteGpu: vi.fn(),
	probeGpu: vi.fn(),
	probeAllGpus: vi.fn()
}));
vi.mock('$lib/api/system', () => ({ fetchSystemDiagnostics: vi.fn(() => Promise.resolve({ checks: [] })) }));
vi.mock('$lib/stores/auth', () => ({ isAdmin: readable(true) }));
vi.mock('$lib/stores/encoders.svelte', () => ({ encodersStore: { refresh: vi.fn() } }));
vi.mock('$lib/api/ws', () => ({ wsClient: { start: vi.fn(), subscribe: vi.fn(() => () => {}) } }));
vi.mock('../../SetupConfigFields.svelte', () => ({ default: () => undefined }));

import TranscodingStep from '../TranscodingStep.svelte';

const view = { completed_at: null, progress: {}, current_step: 'transcoding' } as unknown as SetupView;

const gpu = (id: string, device: string, enabled: boolean, limit: number): GpuView => ({
	id,
	vendor: 'vaapi',
	device_path: device,
	encoder_kinds: ['h264'],
	enabled,
	max_concurrent_tasks: limit,
	active_task_ids: [],
	probe_error: null
});

const GPUS = [gpu('gpu_0', '/dev/dri/renderD128', true, 2), gpu('gpu_1', '/dev/dri/renderD129', false, 3)];

afterEach(() => {
	cleanup();
	setTranscoderEnabled(false);
	vi.clearAllMocks();
});

async function renderLane() {
	setTranscoderEnabled(true);
	mockFetchGpus.mockResolvedValue(GPUS);
	renderComponent(TranscodingStep, { props: { view } });
	const lane = await screen.findByTestId('concurrency-lane-gpu');
	await waitFor(() => expect(within(lane).queryByText('Loading cards...')).toBeNull());
	return lane;
}

describe('TranscodingStep GPU lane', () => {
	it('sits under the GPU card and lists only the enabled cards', async () => {
		const lane = await renderLane();
		const card = screen.getByTestId('gpus-card');
		expect(card.compareDocumentPosition(lane) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
		expect(within(lane).getByTestId('concurrency-card-gpu_0')).toBeInTheDocument();
		expect(within(lane).queryByTestId('concurrency-card-gpu_1')).toBeNull();
		expect(lane).toHaveTextContent('1 of 2 cards enabled, 2 encodes at once');
		// There is no Settings page here to link to; the card is right above.
		expect(within(lane).queryByRole('link')).toBeNull();
		expect(lane).toHaveTextContent('Cards are added, probed and removed under Transcode GPUs.');
	});

	it("saves a card's limit through the GPU API", async () => {
		mockUpdateGpu.mockResolvedValue({ ...GPUS[0], max_concurrent_tasks: 4 });
		const lane = await renderLane();
		await fireEvent.click(
			within(lane).getByRole('button', { name: 'Edit Encodes at once for VAAPI /dev/dri/renderD128' })
		);
		const input = within(lane).getByLabelText('Encodes at once for VAAPI /dev/dri/renderD128');
		await fireEvent.input(input, { target: { value: '4' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		await waitFor(() => expect(mockUpdateGpu).toHaveBeenCalledWith('gpu_0', { max_concurrent_tasks: 4 }));
		await waitFor(() => expect(lane).toHaveTextContent('1 of 2 cards enabled, 4 encodes at once'));
	});
});
