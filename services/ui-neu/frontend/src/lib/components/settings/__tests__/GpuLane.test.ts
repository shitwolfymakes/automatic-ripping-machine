// Open arms the coverage tool reports, none of which can run. All four are
// Svelte's, each a value interpolated into an attribute through a compiled
// `(...) ?? ''`: the card id in `data-testid="concurrency-card-{g.id}"` (58:66)
// and in the error's `id="gpu-lane-error-{g.id}"` (80:82), and the vendor label
// (64:7, hoisted to the input) and device path (70:80) in the input's
// aria-label. A card's id and device path are always strings, and
// `gpuVendorLabel` always returns one.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor } from '$lib/testing/render';
import type { GpuView } from '$lib/types/api.gen';
import { applyLogin, logoutLocal } from '$lib/stores/auth';

const mockUpdateGpu = vi.fn();
vi.mock('$lib/api/gpus', () => ({
	updateGpu: (...a: unknown[]) => mockUpdateGpu(...a)
}));

import GpuLane from '../GpuLane.svelte';

const gpu = (id: string, device: string, enabled: boolean, limit: number): GpuView => ({
	id,
	vendor: 'nvenc',
	device_path: device,
	encoder_kinds: ['h264'],
	enabled,
	max_concurrent_tasks: limit,
	active_task_ids: [],
	probe_error: null
});

const GPUS = [gpu('gpu_0', '/dev/nvidia0', true, 2), gpu('gpu_1', '/dev/dri/renderD128', false, 5)];

beforeEach(() => {
	applyLogin({ access_token: 'tok', expires_at: '', password_must_change: false, role: 'admin' });
});

afterEach(() => {
	cleanup();
	logoutLocal();
	mockUpdateGpu.mockReset();
});

describe('GpuLane', () => {
	it('says the cards are loading until the list has loaded', () => {
		renderComponent(GpuLane, { gpus: GPUS, loaded: false });
		expect(screen.getByText('Loading cards...')).toBeInTheDocument();
		expect(screen.queryByTestId('concurrency-card-gpu_0')).toBeNull();
	});

	it('lists each enabled card with its limit, named by its vendor and path', () => {
		renderComponent(GpuLane, { gpus: GPUS, loaded: true });
		expect(screen.getByTestId('concurrency-card-gpu_0')).toBeInTheDocument();
		expect(screen.queryByTestId('concurrency-card-gpu_1')).toBeNull();
		const input = screen.getByLabelText('Encodes at once for NVENC /dev/nvidia0') as HTMLInputElement;
		expect(input.value).toBe('2');
		expect(input).not.toHaveAttribute('aria-invalid');
		expect(screen.getByText('1 of 2 cards enabled, 2 encodes at once')).toBeInTheDocument();
	});

	it('refuses a limit below 1 inline, tied to its input, without saving', async () => {
		renderComponent(GpuLane, { gpus: GPUS, loaded: true });
		const input = screen.getByLabelText('Encodes at once for NVENC /dev/nvidia0');
		await fireEvent.change(input, { target: { value: '0' } });
		const error = await screen.findByText('Enter a whole number of 1 or more.');
		expect(error).toHaveAttribute('id', 'gpu-lane-error-gpu_0');
		expect(input).toHaveAttribute('aria-invalid', 'true');
		expect(input).toHaveAttribute('aria-describedby', 'gpu-lane-error-gpu_0');
		expect(mockUpdateGpu).not.toHaveBeenCalled();
	});

	it('saves a good limit through the GPU API and clears the earlier refusal', async () => {
		mockUpdateGpu.mockResolvedValue(gpu('gpu_0', '/dev/nvidia0', true, 4));
		renderComponent(GpuLane, { gpus: GPUS, loaded: true });
		const input = screen.getByLabelText('Encodes at once for NVENC /dev/nvidia0');
		await fireEvent.change(input, { target: { value: '0' } });
		await screen.findByText('Enter a whole number of 1 or more.');
		await fireEvent.change(input, { target: { value: '4' } });
		await waitFor(() => expect(screen.queryByText('Enter a whole number of 1 or more.')).toBeNull());
		expect(mockUpdateGpu).toHaveBeenCalledWith('gpu_0', { max_concurrent_tasks: 4 });
		expect(screen.getByText('1 of 2 cards enabled, 4 encodes at once')).toBeInTheDocument();
	});

	it('leaves the input on Enter and on no other key', async () => {
		renderComponent(GpuLane, { gpus: GPUS, loaded: true });
		const input = screen.getByLabelText('Encodes at once for NVENC /dev/nvidia0') as HTMLInputElement;
		input.focus();
		await fireEvent.keyDown(input, { key: 'a' });
		expect(document.activeElement).toBe(input);
		await fireEvent.keyDown(input, { key: 'Enter' });
		expect(document.activeElement).not.toBe(input);
	});

	it('keeps the limits read-only to a guest', () => {
		logoutLocal();
		renderComponent(GpuLane, { gpus: GPUS, loaded: true });
		expect(screen.getByLabelText('Encodes at once for NVENC /dev/nvidia0')).toBeDisabled();
	});
});
