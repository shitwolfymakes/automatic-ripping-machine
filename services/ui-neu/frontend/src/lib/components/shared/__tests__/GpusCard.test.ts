import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, cleanup, waitFor, fireEvent } from '@testing-library/svelte';
import { readable } from 'svelte/store';
import type { WSEnvelope } from '$lib/api/ws';
import { ApiError } from '$lib/api/client';

const mockFetchGpus = vi.fn();
const mockUpdateGpu = vi.fn();
const mockDeleteGpu = vi.fn();
const mockProbeGpu = vi.fn();
const mockProbeAllGpus = vi.fn();
vi.mock('$lib/api/gpus', () => ({
	fetchGpus: (...a: unknown[]) => mockFetchGpus(...a),
	updateGpu: (...a: unknown[]) => mockUpdateGpu(...a),
	deleteGpu: (...a: unknown[]) => mockDeleteGpu(...a),
	probeGpu: (...a: unknown[]) => mockProbeGpu(...a),
	probeAllGpus: (...a: unknown[]) => mockProbeAllGpus(...a)
}));
vi.mock('$lib/stores/auth', () => ({ isAdmin: readable(true) }));
const mockRefreshEncoders = vi.fn();
vi.mock('$lib/stores/encoders.svelte', () => ({
	encodersStore: { refresh: (...a: unknown[]) => mockRefreshEncoders(...a) }
}));

const subscribeMock = vi.fn();
const startMock = vi.fn();
let wsHandler: ((env: WSEnvelope) => void) | null = null;
vi.mock('$lib/api/ws', () => ({
	wsClient: {
		start: () => startMock(),
		subscribe: (topic: string, handler: (env: WSEnvelope) => void) => {
			wsHandler = handler;
			return subscribeMock(topic, handler);
		}
	}
}));

import GpusCard from '../GpusCard.svelte';
import GpusCardHarness from './GpusCardHarness.svelte';

const qsv = {
	id: 'gpu_1',
	vendor: 'qsv',
	device_path: '/dev/dri/renderD128',
	encoder_kinds: ['h264', 'h265'],
	enabled: true,
	max_concurrent_tasks: 1,
	active_task_ids: [],
	last_seen_at: null,
	probed_at: '2026-09-01T00:00:00Z',
	probe_error: null
};

function probedEvent(gpuId: string): WSEnvelope {
	return {
		op: 'event',
		event_id: 'evt_1',
		event_type: 'gpu.probed',
		emitted_at: '2026-09-26T00:00:00Z',
		topic: 'transcode.events',
		job_id: null,
		track_id: null,
		payload: { gpu_id: gpuId }
	};
}

beforeEach(() => {
	mockFetchGpus.mockReset();
	mockUpdateGpu.mockReset();
	mockDeleteGpu.mockReset();
	mockProbeGpu.mockReset();
	mockProbeAllGpus.mockReset();
	mockRefreshEncoders.mockReset();
	subscribeMock.mockReset();
	subscribeMock.mockImplementation(() => vi.fn());
	wsHandler = null;
});
afterEach(() => cleanup());

describe('GpusCard', () => {
	it('renders inventory rows with vendor, device and encoder kinds', async () => {
		mockFetchGpus.mockResolvedValue([qsv, { ...qsv, id: 'gpu_2', vendor: 'vaapi', enabled: false }]);
		render(GpusCard);
		await waitFor(() => expect(screen.getByText('Quick Sync')).toBeInTheDocument());
		expect(screen.getByText('VAAPI')).toBeInTheDocument();
		expect(screen.getAllByText('/dev/dri/renderD128')).toHaveLength(2);
		expect(screen.getAllByText('H265 available')).toHaveLength(2);
		expect(screen.getByText('disabled')).toBeInTheDocument();
	});

	it('shows "Not tested" when probed_at is null', async () => {
		mockFetchGpus.mockResolvedValue([{ ...qsv, probed_at: null }]);
		render(GpusCard);
		await waitFor(() => expect(screen.getByText('Not tested')).toBeInTheDocument());
	});

	it('shows "Nothing verified" when probed with an empty encoder_kinds list', async () => {
		mockFetchGpus.mockResolvedValue([{ ...qsv, encoder_kinds: [] }]);
		render(GpusCard);
		await waitFor(() => expect(screen.getByText('Nothing verified')).toBeInTheDocument());
	});

	it('shows the probe_error text when set', async () => {
		mockFetchGpus.mockResolvedValue([{ ...qsv, probe_error: 'vainfo exited 1' }]);
		render(GpusCard);
		await waitFor(() => expect(screen.getByText('vainfo exited 1')).toBeInTheDocument());
	});

	it('lists each failed encoder under the GPU with its label and reason', async () => {
		mockFetchGpus.mockResolvedValue([{ ...qsv, probe_encoder_errors: { nvenc_av1: 'AV1 not supported' } }]);
		render(GpusCard);
		await waitFor(() => expect(screen.getByText('AV1: AV1 not supported')).toBeInTheDocument());
		expect(screen.getByTestId('gpu-probe-failure-gpu_1-nvenc_av1')).toBeInTheDocument();
	});

	it('renders a 10-bit failure as a muted note and an 8-bit failure as an error', async () => {
		mockFetchGpus.mockResolvedValue([
			{ ...qsv, probe_encoder_errors: { nvenc_h265_10bit: 'no 10-bit', nvenc_av1: 'AV1 not supported' } }
		]);
		render(GpusCard);
		await waitFor(() => expect(screen.getByTestId('gpu-probe-failure-gpu_1-nvenc_av1')).toBeInTheDocument());
		const tenBit = screen.getByTestId('gpu-probe-failure-gpu_1-nvenc_h265_10bit');
		expect(tenBit).toHaveClass('gpus-card-note');
		expect(tenBit).not.toHaveClass('field-error');
		expect(screen.getByTestId('gpu-probe-failure-gpu_1-nvenc_av1')).toHaveClass('field-error');
	});

	it('shows no failure line when no encoder failed', async () => {
		mockFetchGpus.mockResolvedValue([{ ...qsv, probe_encoder_errors: {} }]);
		render(GpusCard);
		await waitFor(() => expect(screen.getByText('Quick Sync')).toBeInTheDocument());
		expect(screen.queryByTestId(/gpu-probe-failure-/)).not.toBeInTheDocument();
	});

	it('shows no failure line for a GPU an older backend sends without encoder errors', async () => {
		expect(qsv).not.toHaveProperty('probe_encoder_errors');
		mockFetchGpus.mockResolvedValue([qsv]);
		render(GpusCard);
		await waitFor(() => expect(screen.getByText('Quick Sync')).toBeInTheDocument());
		expect(screen.queryByTestId(/gpu-probe-failure-/)).not.toBeInTheDocument();
	});

	it('toggling calls updateGpu and applies the response', async () => {
		mockFetchGpus.mockResolvedValue([qsv]);
		mockUpdateGpu.mockResolvedValue({ ...qsv, enabled: false });
		render(GpusCard);
		await waitFor(() => expect(screen.getByRole('switch')).toBeInTheDocument());
		await fireEvent.click(screen.getByRole('switch'));
		await waitFor(() => expect(mockUpdateGpu).toHaveBeenCalledWith('gpu_1', { enabled: false }));
		await waitFor(() => expect(screen.getByText('disabled')).toBeInTheDocument());
		expect(mockRefreshEncoders).toHaveBeenCalledTimes(1);
	});

	it('has no limit input: the card limits live in the concurrency section', async () => {
		mockFetchGpus.mockResolvedValue([qsv]);
		render(GpusCard);
		await screen.findByTestId('gpu-row-gpu_1');
		expect(screen.queryByRole('button', { name: /Edit/ })).toBeNull();
		expect(screen.queryByRole('spinbutton')).toBeNull();
	});

	it('is the deep-link target for the GPU list', async () => {
		mockFetchGpus.mockResolvedValue([qsv]);
		render(GpusCard);
		expect(await screen.findByTestId('gpus-card')).toHaveAttribute('id', 'setting-gpus');
	});

	it('shows the plain numbers when a limit was lowered under running work', async () => {
		mockFetchGpus.mockResolvedValue([{ ...qsv, max_concurrent_tasks: 2, active_task_ids: ['t-1', 't-2', 't-3'] }]);
		render(GpusCard);
		await waitFor(() => expect(screen.getByText('3 / 2 in use')).toBeInTheDocument());
	});

	it('a failed toggle does not refresh encoder availability', async () => {
		mockFetchGpus.mockResolvedValue([qsv]);
		mockUpdateGpu.mockRejectedValue(new Error('HTTP 500'));
		render(GpusCard);
		await waitFor(() => expect(screen.getByRole('switch')).toBeInTheDocument());
		await fireEvent.click(screen.getByRole('switch'));
		await waitFor(() => expect(screen.getByRole('alert')).toBeInTheDocument());
		expect(mockRefreshEncoders).not.toHaveBeenCalled();
	});

	it('the footer says where rows come from and points the card limits at Transcode concurrency', async () => {
		mockFetchGpus.mockResolvedValue([qsv]);
		render(GpusCard);
		await waitFor(() =>
			expect(screen.getByTestId('gpus-card-footnote')).toHaveTextContent(
				"Rows come from device discovery, and each card's encoders are verified by a per-card probe. Re-probe verifies one card without restarting the backend. How many encodes each card runs at once is set under Transcode concurrency."
			)
		);
	});

	it('delete asks for confirmation, then removes the row', async () => {
		mockFetchGpus.mockResolvedValue([qsv]);
		mockDeleteGpu.mockResolvedValue(undefined);
		render(GpusCard);
		await waitFor(() => expect(screen.getByLabelText(/Delete qsv/)).toBeInTheDocument());
		await fireEvent.click(screen.getByLabelText(/Delete qsv/));
		// ConfirmDialog appears; confirm.
		const confirm = await screen.findByRole('button', { name: 'Delete' });
		await fireEvent.click(confirm);
		await waitFor(() => expect(mockDeleteGpu).toHaveBeenCalledWith('gpu_1'));
		await waitFor(() => expect(screen.queryByText('QSV')).not.toBeInTheDocument());
		expect(mockRefreshEncoders).toHaveBeenCalledTimes(1);
	});

	it('a 409 delete shows the in-use message and keeps the row', async () => {
		mockFetchGpus.mockResolvedValue([qsv]);
		// The real client's shape: the server detail as message, the status on the error.
		mockDeleteGpu.mockRejectedValue(new ApiError(409, 'gpu is in use by a running transcode', {}));
		render(GpusCard);
		await waitFor(() => expect(screen.getByLabelText(/Delete qsv/)).toBeInTheDocument());
		await fireEvent.click(screen.getByLabelText(/Delete qsv/));
		const confirm = await screen.findByRole('button', { name: 'Delete' });
		await fireEvent.click(confirm);
		await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('in use by a running transcode'));
		expect(screen.getByText('Quick Sync')).toBeInTheDocument();
		expect(mockRefreshEncoders).not.toHaveBeenCalled();
	});

	it('Re-probe (admin, per row) calls probeGpu', async () => {
		mockFetchGpus.mockResolvedValue([qsv]);
		mockProbeGpu.mockResolvedValue(undefined);
		render(GpusCard);
		await waitFor(() => expect(screen.getByLabelText(/Re-probe qsv/)).toBeInTheDocument());
		await fireEvent.click(screen.getByLabelText(/Re-probe qsv/));
		await waitFor(() => expect(mockProbeGpu).toHaveBeenCalledWith('gpu_1'));
	});

	it('Test encoders calls probeAllGpus', async () => {
		mockFetchGpus.mockResolvedValue([qsv]);
		mockProbeAllGpus.mockResolvedValue(undefined);
		render(GpusCard);
		await waitFor(() => expect(screen.getByRole('button', { name: /test encoders/i })).toBeInTheDocument());
		await fireEvent.click(screen.getByRole('button', { name: /test encoders/i }));
		await waitFor(() => expect(mockProbeAllGpus).toHaveBeenCalled());
	});

	it('a 409 probe response shows its detail', async () => {
		mockFetchGpus.mockResolvedValue([qsv]);
		mockProbeGpu.mockRejectedValue(new Error('That device is claimed by a running transcode.'));
		render(GpusCard);
		await waitFor(() => expect(screen.getByLabelText(/Re-probe qsv/)).toBeInTheDocument());
		await fireEvent.click(screen.getByLabelText(/Re-probe qsv/));
		await waitFor(() =>
			expect(screen.getByRole('alert').textContent).toContain('That device is claimed by a running transcode.')
		);
	});

	it('a gpu.probed WS event for a row triggers a refetch', async () => {
		mockFetchGpus.mockResolvedValue([qsv]);
		render(GpusCard);
		await waitFor(() => expect(screen.getByText('Quick Sync')).toBeInTheDocument());
		expect(mockFetchGpus).toHaveBeenCalledTimes(1);

		mockFetchGpus.mockResolvedValue([{ ...qsv, encoder_kinds: ['h264', 'h265', 'av1'] }]);
		expect(wsHandler).not.toBeNull();
		wsHandler?.(probedEvent('gpu_1'));

		await waitFor(() => expect(mockFetchGpus).toHaveBeenCalledTimes(2));
		// Encoder availability follows gpu.probed in the encoders store.
		expect(mockRefreshEncoders).not.toHaveBeenCalled();
	});

	it('a transcode.events envelope with a different event_type does not trigger a refetch', async () => {
		mockFetchGpus.mockResolvedValue([qsv]);
		render(GpusCard);
		await waitFor(() => expect(screen.getByText('Quick Sync')).toBeInTheDocument());
		expect(mockFetchGpus).toHaveBeenCalledTimes(1);

		expect(wsHandler).not.toBeNull();
		wsHandler?.({ ...probedEvent('gpu_1'), event_type: 'transcode.progress' });

		expect(mockFetchGpus).toHaveBeenCalledTimes(1);
		expect(mockRefreshEncoders).not.toHaveBeenCalled();
	});

	it('releases the subscription on destroy', async () => {
		const unsub = vi.fn();
		subscribeMock.mockReturnValue(unsub);
		mockFetchGpus.mockResolvedValue([qsv]);
		const { unmount } = render(GpusCard);
		await waitFor(() => expect(subscribeMock).toHaveBeenCalledWith('transcode.events', expect.any(Function)));
		unmount();
		expect(unsub).toHaveBeenCalledTimes(1);
	});

	describe('setup walkthrough additions', () => {
		it('starts the socket itself', async () => {
			mockFetchGpus.mockResolvedValue([]);
			render(GpusCard);
			await waitFor(() => expect(startMock).toHaveBeenCalled());
		});

		it('says the list is empty and how it seeds, leaving CPU encoding to the status above it', async () => {
			mockFetchGpus.mockResolvedValue([]);
			render(GpusCard);
			const empty = await screen.findByTestId('gpus-empty');
			expect(empty).toHaveTextContent('No GPUs in the inventory yet.');
			expect(empty).toHaveTextContent('ARM_GPUS');
			expect(empty).not.toHaveTextContent('CPU');
		});

		it('binds its loaded flag and its list, again after every change to the list', async () => {
			let resolve: (v: unknown[]) => void = () => {};
			mockFetchGpus.mockReturnValue(new Promise((r) => (resolve = r)));
			mockUpdateGpu.mockResolvedValue({ ...qsv, enabled: false });
			render(GpusCardHarness);
			const bound = screen.getByTestId('harness-bound');
			expect(bound).toHaveTextContent('loading:');
			resolve([qsv]);
			await waitFor(() => expect(bound).toHaveTextContent(`loaded: ${qsv.id}=true`));
			await fireEvent.click(screen.getByRole('switch'));
			await waitFor(() => expect(bound).toHaveTextContent(`loaded: ${qsv.id}=false`));
		});

		it('lists verified encoders as available chips', async () => {
			mockFetchGpus.mockResolvedValue([{ ...qsv, probed_at: '2026-10-01T00:00:00Z', encoder_kinds: ['h264', 'h265'] }]);
			render(GpusCard);
			expect(await screen.findByText('H264 available')).toBeInTheDocument();
			expect(screen.getByText('H265 available')).toBeInTheDocument();
		});

		it('shows Testing encoders until that device reports, and names where encoding runs', async () => {
			mockFetchGpus.mockResolvedValue([qsv]);
			mockProbeAllGpus.mockResolvedValue(undefined);
			render(GpusCard, { props: { location: { label: 'This server' } } });
			expect(await screen.findByText('This server')).toBeInTheDocument();
			await fireEvent.click(await screen.findByRole('button', { name: /test encoders/i }));
			expect(await screen.findByText('Testing encoders...')).toBeInTheDocument();
			wsHandler?.({
				op: 'event',
				event_id: 'evt_1',
				event_type: 'gpu.probed',
				emitted_at: '2026-10-01T00:00:00Z',
				topic: 'transcode.events',
				job_id: null,
				track_id: null,
				payload: { gpu_id: 'gpu_1' }
			});
			await waitFor(() => expect(screen.queryByText('Testing encoders...')).toBeNull());
		});
	});
});
