import type { TranscodeTaskView } from '$lib/types/api.gen';

type EncoderFields = Pick<TranscodeTaskView, 'encoder' | 'encoder_device' | 'cpu_fallback_reason'>;

/**
 * What the transcode card shows for where a task encodes: `nvenc_h265 on nvidia://0`, or
 * `cpu_h265 on the CPU`. Null for a task with no recorded encoder (passthrough, audio, or
 * spawned before the backend recorded it).
 */
export function encoderChoiceLabel(task: EncoderFields): string | null {
	if (!task.encoder) return null;
	const encoder = task.encoder === 'preset' ? "the preset's own encoder" : task.encoder;
	return `${encoder} on ${task.encoder_device ?? 'the CPU'}`;
}

/** Why a GPU-capable profile ran on the CPU instead; null when it did not fall back. */
export function cpuFallbackNote(task: EncoderFields): string | null {
	return task.cpu_fallback_reason ? `On the CPU instead of a GPU: ${task.cpu_fallback_reason}` : null;
}
