import { describe, it, expect } from 'vitest';
import { namesOf, outputNames, typedFileName, type OutputName } from '../output-names';
import type { JobNamingPreviewResponse } from '$lib/types/api.gen';

const item = (track_id: string, output_path: string) => ({
	track_id,
	output_path,
	output_dir: output_path.slice(0, output_path.lastIndexOf('/')),
	output_name: output_path.slice(output_path.lastIndexOf('/') + 1)
});
const preview = (
	paths: Record<string, string>,
	o: Partial<JobNamingPreviewResponse> = {}
): JobNamingPreviewResponse => ({
	routed: true,
	session_name: 'TV · HEVC 1080p',
	job_output_dir: '',
	job_output_name: '',
	items: Object.entries(paths).map(([id, p]) => item(id, p)),
	...o
});

describe('outputNames', () => {
	it('splits the shared folder from each name, extensions dropped', () => {
		const out = outputNames(
			preview({
				a: 'TV/BSG (2004)/Season 04/BSG (2004) - s04e01 - He That Believeth in Me.mkv',
				b: 'TV/BSG (2004)/Season 04/BSG (2004) - s04e02 - Six of One.mkv'
			})
		);
		expect(out?.session).toBe('TV · HEVC 1080p');
		expect(out?.folder).toBe('TV/BSG (2004)/Season 04/');
		expect(out?.names.get('a')).toEqual({
			prefix: '',
			stem: 'BSG (2004) - s04e01 - He That Believeth in Me',
			path: 'TV/BSG (2004)/Season 04/BSG (2004) - s04e01 - He That Believeth in Me.mkv'
		});
	});
	it('keeps a sub-folder of one track as its prefix', () => {
		const out = outputNames(
			preview({ a: 'TV/Show/Season 04/Ep.mkv', b: 'TV/Show/Season 04/Extras/Deleted scenes.mkv' })
		);
		expect(out?.folder).toBe('TV/Show/Season 04/');
		expect(out?.names.get('b')).toMatchObject({ prefix: 'Extras/', stem: 'Deleted scenes' });
	});
	it('backs up to the folder the outputs share', () => {
		const out = outputNames(preview({ a: 'TV/Show/Season 01/x.mkv', b: 'TV/Show/Extras/y.mkv' }));
		expect(out?.folder).toBe('TV/Show/');
		expect(out?.names.get('a')?.prefix).toBe('Season 01/');
	});
	it('drops only the last extension of a name with dots in it', () => {
		const out = outputNames(preview({ a: 'out/S.W.A.T. - s01e01.mkv', b: 'out/README' }));
		expect(out?.names.get('a')?.stem).toBe('S.W.A.T. - s01e01');
		expect(out?.names.get('b')?.stem).toBe('README');
	});
	it('is null when no session is routed', () => {
		expect(outputNames(preview({}, { routed: false }))).toBeNull();
	});
	it('has no session name when the preview gives none', () => {
		expect(outputNames(preview({}, { session_name: null }))).toMatchObject({ session: null, folder: '' });
	});
});

describe('typedFileName', () => {
	const named = (path: string): OutputName => ({ prefix: '', stem: '', path });
	const mkv = named('TV/Mr. Robot/Season 01/Mr. Robot - s01e01.mkv');

	it("puts the name's extension back, so a dot in the text is not read as one", () => {
		expect(typedFileName('  Mr. Robot - S01E01 Pilot ', mkv)).toBe('Mr. Robot - S01E01 Pilot.mkv');
		expect(typedFileName('S01E01 Pt. 2', mkv)).toBe('S01E01 Pt. 2.mkv');
	});
	it('leaves text that already ends in the extension, in either case', () => {
		expect(typedFileName('Pilot.mkv', mkv)).toBe('Pilot.mkv');
		expect(typedFileName('Pilot.MKV', mkv)).toBe('Pilot.MKV');
	});
	it('keeps blank text blank, so the name goes back to the automatic one', () => {
		expect(typedFileName('   ', mkv)).toBe('');
	});
	it('adds nothing for a name with no extension, whatever its folders are called', () => {
		expect(typedFileName('Dr. Who', named('TV/Dr. Who/README'))).toBe('Dr. Who');
	});
	it('adds nothing for a track the preview does not name', () => {
		expect(typedFileName(' Typed ', undefined)).toBe('Typed');
	});
});

describe('namesOf', () => {
	it('splits paths by track id like the naming preview, with no session', () => {
		const out = namesOf({
			a: 'TV/Show/Season 01/Show - s01e01.mkv',
			b: 'TV/Show/Season 01/Extras/Gag reel.mkv'
		});
		expect(out.session).toBeNull();
		expect(out.folder).toBe('TV/Show/Season 01/');
		expect(out.names.get('a')).toEqual({
			prefix: '',
			stem: 'Show - s01e01',
			path: 'TV/Show/Season 01/Show - s01e01.mkv'
		});
		expect(out.names.get('b')).toEqual({
			prefix: 'Extras/',
			stem: 'Gag reel',
			path: 'TV/Show/Season 01/Extras/Gag reel.mkv'
		});
	});

	it('gives no names for no paths', () => {
		expect(namesOf({})).toEqual({ session: null, folder: '', names: new Map() });
	});
});
