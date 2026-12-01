import type { GpuView } from '$lib/types/api.gen';

export interface GpuRowState {
	dot: 'off' | 'ok' | 'warn';
	label: string;
}

/**
 * What one GPU row shows: disabled, available, or "n / max in use". The
 * numbers are never clamped: a limit lowered under running work reads
 * "3 / 2 in use".
 */
export function gpuRowState(gpu: Pick<GpuView, 'enabled' | 'max_concurrent_tasks' | 'active_task_ids'>): GpuRowState {
	if (!gpu.enabled) return { dot: 'off', label: 'disabled' };
	const used = (gpu.active_task_ids ?? []).length;
	if (used === 0) return { dot: 'ok', label: 'available' };
	return {
		dot: used >= gpu.max_concurrent_tasks ? 'warn' : 'ok',
		label: `${used} / ${gpu.max_concurrent_tasks} in use`
	};
}
