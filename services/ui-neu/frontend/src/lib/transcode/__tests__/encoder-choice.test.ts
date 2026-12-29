import { describe, it, expect } from 'vitest';
import { cpuFallbackNote, encoderChoiceLabel } from '../encoder-choice';

const none = { encoder: null, encoder_device: null, cpu_fallback_reason: null };

describe('encoderChoiceLabel', () => {
	it('names the encoder and its device', () => {
		expect(encoderChoiceLabel({ ...none, encoder: 'nvenc_h265', encoder_device: 'nvidia://0' })).toBe(
			'nvenc_h265 on nvidia://0'
		);
	});

	it('names the CPU when no device ran it', () => {
		expect(encoderChoiceLabel({ ...none, encoder: 'cpu_h265' })).toBe('cpu_h265 on the CPU');
	});

	it("reads the preset's own encoder", () => {
		expect(encoderChoiceLabel({ ...none, encoder: 'preset' })).toBe("the preset's own encoder on the CPU");
	});

	it('is null with no recorded encoder', () => {
		expect(encoderChoiceLabel(none)).toBeNull();
	});
});

describe('cpuFallbackNote', () => {
	it('reads why the task fell back', () => {
		expect(cpuFallbackNote({ ...none, encoder: 'cpu_h265', cpu_fallback_reason: 'no GPU is enabled' })).toBe(
			'On the CPU instead of a GPU: no GPU is enabled'
		);
	});

	it('is null without a fallback', () => {
		expect(cpuFallbackNote({ ...none, encoder: 'nvenc_h265', encoder_device: 'nvidia://0' })).toBeNull();
	});
});
