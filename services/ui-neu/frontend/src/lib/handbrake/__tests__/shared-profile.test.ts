import { describe, expect, it } from 'vitest';
import type { EncoderAvailabilityView, SharedProfileView, TranscodePresetCreateRequest } from '$lib/types/api.gen';
import { initialDraft, draftToCreate } from '../draft';
import { exportFileName, sharedNotes, sharedRows } from '../shared-profile';

const NVENC: EncoderAvailabilityView = {
	id: 'nvenc_h264',
	label: 'NVIDIA H.264',
	group: 'nvenc',
	engine: 'handbrake',
	kind: 'gpu',
	vendor: 'nvenc',
	codec: 'h264',
	available: true,
	reason: null
};

function profile(over: Partial<TranscodePresetCreateRequest> = {}): TranscodePresetCreateRequest {
	return {
		name: 'Plex',
		media_type: 'tv',
		tool: 'handbrake',
		preset_ref: null,
		handbrake_settings: { common: { PictureWidth: 1920 }, encoders: { nvenc_h264: { VideoPreset: 'slow' } } },
		family_bases: null,
		behaviours: { deinterlace: 'auto', hw_decode: 'auto', ten_bit: 'allow_8bit', language_lists: 'leave' },
		imported: true,
		container: 'mkv',
		encoder: 'nvenc_h264',
		extra_args: null,
		...over
	};
}
function shared(over: Partial<SharedProfileView> = {}): SharedProfileView {
	return { profile: profile(), warnings: [], issues: [], ...over };
}

describe('exportFileName', () => {
	it.each([
		['Plex 1080p H.265', 'Plex-1080p-H.265.arm-profile.json'],
		['../a/b: c', 'a-b-c.arm-profile.json'],
		['***', 'profile.arm-profile.json']
	])('names %s', (name, file) => expect(exportFileName(name)).toBe(file));
});

describe('sharedRows', () => {
	it('names what the profile does, with the number of settings', () => {
		expect(sharedRows(profile(), [NVENC])).toEqual([
			['Name', 'Plex'],
			['Media type', 'tv'],
			['Encoder', 'NVIDIA H.264'],
			['Base preset', 'None'],
			['Container', 'mkv'],
			['HandBrake settings', '2']
		]);
	});

	it('shows the extra arguments and the base preset', () => {
		const rows = sharedRows(profile({ extra_args: '--optimize', preset_ref: 'Fast 1080p30' }), []);
		expect(rows).toContainEqual(['Extra args', '--optimize']);
		expect(rows).toContainEqual(['Base preset', 'Fast 1080p30']);
		expect(rows).toContainEqual(['Encoder', 'nvenc_h264']);
	});
});

describe('sharedNotes', () => {
	it('has nothing to say about a complete profile that runs here', () => {
		expect(sharedNotes(shared(), [NVENC])).toEqual([]);
	});

	it('names an encoder this ARM does not have, with the reason', () => {
		const off = { ...NVENC, available: false, reason: 'No NVIDIA GPU' };
		expect(sharedNotes(shared(), [off])).toEqual(['NVIDIA H.264 is not available on this ARM: No NVIDIA GPU']);
		expect(sharedNotes(shared(), [{ ...off, reason: null }])).toEqual(['NVIDIA H.264 is not available on this ARM']);
	});

	it('names the settings taken from this ARM', () => {
		const open = profile({ behaviours: { deinterlace: 'off' } });
		const note = "Follows this ARM's own settings: Hardware decoding, 10-bit on a GPU without 10-bit, Language lists";
		expect(sharedNotes(shared({ profile: open }), [NVENC])).toEqual([note]);
		expect(sharedNotes(shared({ profile: profile({ behaviours: null }) }), [NVENC])[0]).toContain('Deinterlacing');
	});

	it('leaves those settings out for a profile they do not apply to', () => {
		const music = profile({ tool: 'abcde', encoder: 'preset', behaviours: null });
		expect(sharedNotes(shared({ profile: music }), [])).toEqual([]);
	});

	it('says nothing of the encoder for a profile that names none', () => {
		const off = { ...NVENC, available: false };
		expect(sharedNotes(shared({ profile: profile({ encoder: undefined }) }), [off])).toEqual([]);
	});

	it('lists the warnings, then the issues', () => {
		const issue = { key: 'x', encoder: null, code: 'unknown_key' as const, message: 'bad x' };
		expect(sharedNotes(shared({ warnings: ['older'], issues: [issue] }), [NVENC])).toEqual(['older', 'bad x']);
	});
});

describe('a shared profile as a draft', () => {
	it('is saved exactly as shared', () => {
		const source = profile({ family_bases: {}, extra_args: '--optimize' });
		expect(draftToCreate(initialDraft(source))).toEqual(source);
	});
});
