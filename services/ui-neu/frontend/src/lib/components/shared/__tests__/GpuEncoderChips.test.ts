import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import type { GpuView } from '$lib/types/api.gen';
import GpuEncoderChips from '../GpuEncoderChips.svelte';

afterEach(cleanup);

const gpu: GpuView = {
	id: 'gpu_1',
	vendor: 'qsv',
	device_path: '/dev/dri/renderD128',
	encoder_kinds: [],
	enabled: true,
	max_concurrent_tasks: 1,
	active_task_ids: [],
	last_seen_at: null,
	probed_at: null,
	probe_error: null
};

describe('GpuEncoderChips', () => {
	it('shows only "Not tested" for a GPU that was never probed', () => {
		renderComponent(GpuEncoderChips, { props: { gpu } });
		expect(screen.getByText('Not tested')).toBeInTheDocument();
		expect(screen.queryByText('Nothing verified')).not.toBeInTheDocument();
		expect(screen.queryByText(/available/)).not.toBeInTheDocument();
	});

	it('shows only "Nothing verified" for a tested GPU with no encoders', () => {
		renderComponent(GpuEncoderChips, { props: { gpu: { ...gpu, probed_at: '2026-09-01T00:00:00Z' } } });
		expect(screen.getByText('Nothing verified')).toBeInTheDocument();
		expect(screen.queryByText('Not tested')).not.toBeInTheDocument();
		expect(screen.queryByText(/available/)).not.toBeInTheDocument();
	});

	it('shows one upper-cased "available" chip per verified encoder', () => {
		renderComponent(GpuEncoderChips, {
			props: { gpu: { ...gpu, probed_at: '2026-09-01T00:00:00Z', encoder_kinds: ['h264', 'hevc'] } }
		});
		expect(screen.getByText('H264 available')).toBeInTheDocument();
		expect(screen.getByText('HEVC available')).toBeInTheDocument();
		expect(screen.queryByText('Not tested')).not.toBeInTheDocument();
		expect(screen.queryByText('Nothing verified')).not.toBeInTheDocument();
	});

	it('spells out a 10-bit encoder kind', () => {
		renderComponent(GpuEncoderChips, {
			props: { gpu: { ...gpu, probed_at: '2026-09-01T00:00:00Z', encoder_kinds: ['h265', 'h265_10'] } }
		});
		expect(screen.getByText('H265 available')).toBeInTheDocument();
		expect(screen.getByText('H265 10-bit available')).toBeInTheDocument();
	});

	it.each([
		['with encoders', ['h264']],
		['with none verified', []]
	])('says how long ago a GPU %s was tested', (_name, encoder_kinds) => {
		// Results stay as they are across an update until the GPU is tested again.
		const probed_at = new Date(Date.now() - 49 * 3_600_000).toISOString();
		renderComponent(GpuEncoderChips, { props: { gpu: { ...gpu, probed_at, encoder_kinds } } });
		expect(screen.getByTestId('gpu-tested')).toHaveTextContent('Tested 2d ago');
	});

	it('gives no test time for a GPU that was never probed', () => {
		renderComponent(GpuEncoderChips, { props: { gpu } });
		expect(screen.queryByTestId('gpu-tested')).not.toBeInTheDocument();
	});
});
