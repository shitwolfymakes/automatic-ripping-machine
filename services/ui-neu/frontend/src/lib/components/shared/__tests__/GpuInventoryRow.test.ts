import { describe, it, expect, afterEach } from 'vitest';
import { createRawSnippet } from 'svelte';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import type { GpuView } from '$lib/types/api.gen';
import GpuInventoryRow from '../GpuInventoryRow.svelte';

function gpu(over: Partial<GpuView> = {}): GpuView {
	return {
		id: 'gpu_1',
		vendor: 'vaapi',
		device_path: '/dev/dri/renderD128',
		encoder_kinds: ['h264'],
		enabled: true,
		max_concurrent_tasks: 2,
		active_task_ids: [],
		last_seen_at: null,
		probed_at: null,
		probe_error: null,
		...over
	} as GpuView;
}

const dot = () => document.querySelector('.status-dot') as HTMLElement;

describe('GpuInventoryRow', () => {
	afterEach(() => cleanup());

	it('shows the vendor, the device path and an available state', () => {
		renderComponent(GpuInventoryRow, { props: { gpu: gpu() } });
		expect(screen.getByText('VAAPI')).toBeInTheDocument();
		expect(screen.getByText('/dev/dri/renderD128')).toHaveAttribute('title', '/dev/dri/renderD128');
		expect(screen.getByText('available')).toBeInTheDocument();
		expect(dot()).toHaveAttribute('data-status', 'ok');
	});

	it('names the vendors people know', () => {
		renderComponent(GpuInventoryRow, { props: { gpu: gpu({ vendor: 'qsv' }) } });
		expect(screen.getByText('Quick Sync')).toBeInTheDocument();
	});

	it('upper-cases a vendor it has no friendly name for', () => {
		renderComponent(GpuInventoryRow, { props: { gpu: gpu({ vendor: 'amf' as GpuView['vendor'] }) } });
		expect(screen.getByText('AMF')).toBeInTheDocument();
	});

	it('a full device shows n / max in use as a warning', () => {
		renderComponent(GpuInventoryRow, { props: { gpu: gpu({ active_task_ids: ['t-1', 't-2'] }) } });
		expect(screen.getByText('2 / 2 in use')).toBeInTheDocument();
		expect(dot()).toHaveAttribute('data-status', 'warn');
	});

	it('a device with room left shows n / max in use as ok', () => {
		renderComponent(GpuInventoryRow, { props: { gpu: gpu({ max_concurrent_tasks: 3, active_task_ids: ['t-1'] }) } });
		expect(screen.getByText('1 / 3 in use')).toBeInTheDocument();
		expect(dot()).toHaveAttribute('data-status', 'ok');
	});

	it('shows the plain numbers when more tasks run than the limit allows', () => {
		renderComponent(GpuInventoryRow, { props: { gpu: gpu({ active_task_ids: ['t-1', 't-2', 't-3'] }) } });
		expect(screen.getByText('3 / 2 in use')).toBeInTheDocument();
		expect(dot()).toHaveAttribute('data-status', 'warn');
	});

	it('a disabled device reads disabled whatever it is running', () => {
		renderComponent(GpuInventoryRow, { props: { gpu: gpu({ enabled: false, active_task_ids: ['t-1'] }) } });
		expect(screen.getByText('disabled')).toBeInTheDocument();
		expect(dot()).toHaveAttribute('data-status', 'off');
	});

	it('renders the caller’s kinds and controls snippets around the state', () => {
		const kinds = createRawSnippet(() => ({ render: () => '<span>H264 available</span>' }));
		const controls = createRawSnippet(() => ({ render: () => '<button type="button">Re-probe</button>' }));
		renderComponent(GpuInventoryRow, { props: { gpu: gpu(), kinds, controls } });
		expect(screen.getByText('H264 available')).toBeInTheDocument();
		expect(screen.getByRole('button', { name: 'Re-probe' })).toBeInTheDocument();
	});
});
