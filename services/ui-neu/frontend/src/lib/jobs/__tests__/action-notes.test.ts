import { describe, it, expect } from 'vitest';
import { applyNote, identifyNote } from '$lib/jobs/action-notes';

const resolved = (fan_out?: unknown[]) => ({ fan_out }) as any;
const applied = (status: string, tasks?: unknown[]) => ({ session_application: { status }, tasks }) as any;

describe('identifyNote', () => {
	it('has no note when the resolve has no fan_out', () => {
		expect(identifyNote(resolved())).toBeNull();
	});
	it('has no note when fan_out is empty', () => {
		expect(identifyNote(resolved([]))).toBeNull();
	});
	const queued = { status: 'queued', skipped_reason: null };
	const held = { status: 'waiting_identify', skipped_reason: 'no_outputs' };
	it('says one session queued, singular', () => {
		expect(identifyNote(resolved([queued]))).toBe('1 session queued');
	});
	it('says several sessions queued, plural', () => {
		expect(identifyNote(resolved([queued, queued, queued]))).toBe('3 sessions queued');
	});
	it('counts the held ones apart from the queued ones', () => {
		expect(identifyNote(resolved([queued, held, held]))).toBe('1 session queued, 2 held');
	});
	it('says none queued when every session stays held', () => {
		expect(identifyNote(resolved([held]))).toBe('0 sessions queued, 1 held');
	});
	const waits = { status: 'waiting_identify', skipped_reason: 'no_tracks' };
	it('counts the ones waiting for the rip apart from the held ones', () => {
		expect(identifyNote(resolved([queued, held, waits]))).toBe('1 session queued, 1 held, 1 waits for the rip');
	});
	it('says how many wait for the rip, plural', () => {
		expect(identifyNote(resolved([waits, waits]))).toBe('0 sessions queued, 2 wait for the rip');
	});
});

describe('applyNote', () => {
	it('says the rip has to finish when parked pre-rip', () => {
		expect(applyNote(applied('waiting_identify'), false)).toBe('Session parked; applies when the rip finishes');
	});
	it('just says waiting when parked post-rip', () => {
		expect(applyNote(applied('waiting_identify'), true)).toBe('Session parked; waiting');
	});
	it('counts 0 tasks when the response has no tasks field', () => {
		expect(applyNote(applied('applied'), false)).toBe('0 transcode tasks queued');
	});
	it('says one transcode task queued, singular', () => {
		expect(applyNote(applied('applied', [{}]), false)).toBe('1 transcode task queued');
	});
	it('says several transcode tasks queued, plural', () => {
		expect(applyNote(applied('applied', [{}, {}]), true)).toBe('2 transcode tasks queued');
	});
});
