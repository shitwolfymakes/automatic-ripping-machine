// This file also covers PresetBehaviours, which has no test file of its own. The coverage tool reports
// open arms there that are Svelte's: `<select value={...}>` and `<option value={...}>` compile to
// `(... ) ?? ''`, and neither value is ever null (`current` falls back to '', option values are strings).
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor, within } from '$lib/testing/render';
import type { EncoderAvailabilityView, HandbrakeSchemaSlimView, TranscodePresetView } from '$lib/types/api.gen';
import plexImport from '$lib/handbrake/__tests__/fixtures/plex-import-response.json';
import { MISSING_BASE } from '$lib/handbrake/base-match';
import fixture from '$lib/handbrake/__tests__/fixtures/slim-schema.json';
import { ApiError } from '$lib/api/client';
import { fetchBuiltinPreset, fetchHandbrakeSchema, refreshHandbrakeSchema } from '$lib/api/handbrake-schema';
import {
	createTranscodePreset,
	exportTranscodePreset,
	parseHandbrakeImport,
	updateTranscodePreset
} from '$lib/api/transcode-presets';
import { downloadJson } from '$lib/utils/download-json';
import { handbrakeSchema } from '$lib/stores/handbrake-schema.svelte';
import { stopEncoderEvents } from '$lib/stores/encoders.svelte';
import PresetSidebar from '../PresetSidebar.svelte';

vi.mock('$lib/api/handbrake-schema', () => ({
	fetchHandbrakeSchema: vi.fn(),
	fetchBuiltinPreset: vi.fn(),
	refreshHandbrakeSchema: vi.fn()
}));
vi.mock('$lib/api/transcode-presets', () => ({
	createTranscodePreset: vi.fn(),
	updateTranscodePreset: vi.fn(),
	exportTranscodePreset: vi.fn(),
	parseHandbrakeImport: vi.fn()
}));
vi.mock('$lib/utils/download-json', () => ({ downloadJson: vi.fn() }));
const encoders = vi.hoisted(() => ({ list: [] as unknown[] }));
vi.mock('$lib/api/encoders', () => ({ fetchEncoders: () => Promise.resolve(encoders.list) }));
vi.mock('$lib/api/ws', () => ({ wsClient: { start: vi.fn(), subscribe: vi.fn(() => () => {}) } }));

const schema = fixture as unknown as HandbrakeSchemaSlimView;

function enc(id: string, over: Partial<EncoderAvailabilityView> = {}): EncoderAvailabilityView {
	return {
		id,
		label: id,
		group: 'any',
		engine: 'handbrake',
		kind: 'any',
		vendor: null,
		codec: null,
		available: true,
		reason: null,
		...over
	};
}
const ENCODERS = [
	enc('preset', { group: 'preset', kind: 'preset' }),
	enc('any_h264'),
	enc('any_h265'),
	enc('nvenc_h264', { group: 'nvenc', kind: 'gpu', vendor: 'nvenc', label: 'NVIDIA H.264' }),
	enc('vaapi_h264', { group: 'vaapi', kind: 'gpu', vendor: 'vaapi', engine: 'ffmpeg_vaapi', label: 'AMD H.264' })
];

function preset(over: Partial<TranscodePresetView> = {}): TranscodePresetView {
	return {
		id: 't1',
		name: 'Movies',
		media_type: 'movie',
		is_builtin: false,
		tool: 'handbrake',
		preset_ref: 'H.264 MKV 1080p30',
		handbrake_settings: null,
		family_bases: null,
		behaviours: null,
		imported: false,
		issues: [],
		host_notes: [],
		container: 'mkv',
		encoder: 'any_h264',
		extra_args: null,
		created_by_user_id: null,
		created_at: null,
		updated_at: null,
		...over
	};
}

function mount(
	props: Partial<{
		preset: TranscodePresetView | null;
		mode: 'new' | 'edit' | 'view';
		usage: number;
		onclone: (p: TranscodePresetView) => void;
	}>
) {
	const onclose = vi.fn();
	const onsaved = vi.fn();
	renderComponent(PresetSidebar, { props: { preset: null, mode: 'new', usage: 0, onclose, onsaved, ...props } });
	return { onclose, onsaved };
}

async function ready() {
	await screen.findByRole('tablist');
}

async function openTab(name: string) {
	await fireEvent.click(screen.getByRole('tab', { name: new RegExp(`^${name}`) }));
}

function save() {
	return fireEvent.click(screen.getByRole('button', { name: 'Save' }));
}

beforeEach(() => {
	handbrakeSchema.reset();
	encoders.list = ENCODERS;
	vi.mocked(fetchHandbrakeSchema).mockResolvedValue(schema);
	vi.mocked(fetchBuiltinPreset).mockResolvedValue({ PictureHeight: 1080, VideoEncoder: 'x264' });
});

afterEach(() => {
	cleanup();
	stopEncoderEvents();
	vi.clearAllMocks();
});

describe('header', () => {
	it.each([
		['new', 'New transcode preset'],
		['edit', 'Edit transcode preset'],
		['view', 'View transcode preset']
	] as const)('titles %s mode "%s"', async (mode, title) => {
		mount({ mode, preset: mode === 'new' ? null : preset() });
		expect(await screen.findByRole('dialog', { name: title })).toBeInTheDocument();
	});

	it('offers no Import in view mode', () => {
		mount({ mode: 'view', preset: preset() });
		expect(screen.queryByRole('button', { name: 'Import preset' })).not.toBeInTheDocument();
	});

	it('Close and Cancel call onclose', async () => {
		const { onclose } = mount({});
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
		expect(onclose).toHaveBeenCalledTimes(1);
	});
});

describe('view mode', () => {
	it('is read-only with no Save', async () => {
		const { onclose } = mount({ mode: 'view', preset: preset({ is_builtin: true }) });
		await ready();
		expect(screen.getByTestId('tp-name')).toBeDisabled();
		expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument();
		const note = screen.getByText(/built-in preset and can't be edited/).closest('.alert')!;
		expect(note).toHaveClass('alert-warning');
		expect(note.querySelector('svg')).toHaveAttribute('data-icon', 'warning');
		await openTab('Chapters');
		expect(screen.getByLabelText('Create chapter markers')).toBeDisabled();
		// The header's close button, then the footer's Close.
		const [, footerClose] = screen.getAllByRole('button', { name: 'Close' });
		await fireEvent.click(footerClose);
		expect(onclose).toHaveBeenCalledTimes(1);
	});
});

describe('base preset', () => {
	it('fetches a built-in once per name and shows its values as inherited', async () => {
		mount({ mode: 'edit', preset: preset({ preset_ref: null }) });
		await ready();
		const base = screen.getByTestId('tp-preset-ref');
		expect(within(base).getByRole('option', { name: 'None (HandBrake defaults)' })).toBeInTheDocument();
		await fireEvent.change(base, { target: { value: 'Fast 1080p30' } });
		await waitFor(() => expect(fetchBuiltinPreset).toHaveBeenCalledWith('Fast 1080p30'));
		await openTab('Dimensions');
		await waitFor(() => expect(screen.getByLabelText('Maximum height')).toHaveAttribute('placeholder', '1080'));
		await fireEvent.change(base, { target: { value: '' } });
		expect(screen.getByLabelText('Maximum height')).toHaveAttribute('placeholder', '0');
		await fireEvent.change(base, { target: { value: 'Fast 1080p30' } });
		expect(fetchBuiltinPreset).toHaveBeenCalledTimes(1);
	});

	it('loads the stored base on open and inherits defaults when the fetch fails', async () => {
		vi.mocked(fetchBuiltinPreset).mockRejectedValue(new Error('404'));
		mount({ mode: 'edit', preset: preset({ preset_ref: 'Fast 480p30' }) });
		await ready();
		await waitFor(() => expect(fetchBuiltinPreset).toHaveBeenCalledWith('Fast 480p30'));
		await openTab('Dimensions');
		expect(screen.getByLabelText('Maximum height')).toHaveAttribute('placeholder', '0');
	});

	it('does not fetch a profile name for abcde', async () => {
		mount({ mode: 'edit', preset: preset({ tool: 'abcde', encoder: 'preset', preset_ref: 'flac' }) });
		await waitFor(() => expect(fetchHandbrakeSchema).toHaveBeenCalled());
		expect(fetchBuiltinPreset).not.toHaveBeenCalled();
	});
});

describe('which settings show', () => {
	it('a pinned VAAPI encoder hides the tabs and says why', async () => {
		mount({ mode: 'edit', preset: preset({ encoder: 'vaapi_h264' }) });
		expect(
			await screen.findByText(
				'HandBrake settings do not apply to AMD VAAPI encoders. Only the container and extra args are used.'
			)
		).toBeInTheDocument();
		expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
	});

	it('a tool other than HandBrake shows neither tabs nor the note', async () => {
		mount({ mode: 'edit', preset: preset({ tool: 'none', encoder: 'preset' }) });
		await waitFor(() => expect(fetchHandbrakeSchema).toHaveBeenCalled());
		expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
		expect(screen.queryByText(/do not apply to AMD/)).not.toBeInTheDocument();
	});

	it('the Video tab lists common keys, then a card per reachable encoder, with the AMD note', async () => {
		mount({ mode: 'edit', preset: preset() });
		await ready();
		await openTab('Video');
		expect(screen.getByRole('heading', { name: 'All encoders' })).toBeInTheDocument();
		expect(screen.getByRole('heading', { name: 'Per encoder' })).toBeInTheDocument();
		expect(screen.getByLabelText('Rate control mode')).toBeInTheDocument();
		await waitFor(() => expect(screen.getByRole('region', { name: 'NVIDIA H.264' })).toBeInTheDocument());
		expect(screen.getByRole('region', { name: 'x264' })).toBeInTheDocument();
		expect(
			screen.getByText(
				'AMD devices encode with ffmpeg, which cannot apply these settings. Because this preset has HandBrake settings, it skips AMD devices and uses another GPU or the CPU.'
			)
		).toBeInTheDocument();
	});

	it('the Video tab sections each carry a line saying what they hold', async () => {
		mount({ mode: 'edit', preset: preset() });
		await ready();
		await openTab('Video');
		expect(screen.getByText('These apply whichever device runs the encode.')).toBeInTheDocument();
		expect(
			screen.getByText(
				'any_h264 can land on the encoders below. Each keeps its own speed preset, profile, level and quality, because the values differ between them.'
			)
		).toBeInTheDocument();
	});

	it('a tab shows a group heading only for a group with a visible field', async () => {
		mount({ mode: 'edit', preset: preset() });
		await ready();
		await openTab('Dimensions');
		for (const group of ['Size', 'Cropping', 'Pixel aspect', 'Padding', 'Orientation']) {
			expect(screen.getByRole('heading', { name: group })).toBeInTheDocument();
		}
		await fireEvent.input(screen.getByRole('searchbox'), { target: { value: 'Rotate' } });
		expect(screen.getByRole('heading', { name: 'Orientation' })).toBeInTheDocument();
		expect(screen.queryByRole('heading', { name: 'Size' })).toBeNull();
	});

	it('an encoder card field links to its family docs page', async () => {
		mount({ mode: 'edit', preset: preset() });
		await ready();
		await openTab('Video');
		const card = await screen.findByRole('region', { name: 'NVIDIA H.264' });
		const link = within(card).getAllByRole('link')[0];
		expect(link).toHaveAttribute('href', 'https://handbrake.fr/docs/en/latest/technical/video-nvenc.html');
	});

	it('names the preset as This preset when the encoder is not in the catalog', async () => {
		encoders.list = [];
		mount({ mode: 'edit', preset: preset({ encoder: 'nvenc_h264' }) });
		await ready();
		await openTab('Video');
		expect(screen.getByText(/^This preset can land on the encoders below/)).toBeInTheDocument();
	});

	it('x264 advanced options appear on the x264 card only', async () => {
		const encoders = { x264: { x264UseAdvancedOptions: true } };
		mount({ mode: 'edit', preset: preset({ handbrake_settings: { common: {}, encoders } }) });
		await ready();
		await openTab('Video');
		await screen.findByRole('region', { name: 'x264' });
		for (const label of ['Use x264 advanced options', 'x264 advanced options']) {
			const found = screen.getAllByLabelText(label);
			expect(found).toHaveLength(1);
			expect(within(screen.getByRole('region', { name: 'x264' })).getByLabelText(label)).toBe(found[0]);
			expect(within(screen.getByRole('region', { name: 'NVIDIA H.264' })).queryByLabelText(label)).toBeNull();
		}
	});

	it('an expanded card shows the encoder default as inherited', async () => {
		mount({ mode: 'edit', preset: preset() });
		await ready();
		await openTab('Video');
		const card = await screen.findByRole('region', { name: 'x264' });
		expect((within(card).getByLabelText('Encoder preset') as HTMLSelectElement).value).toBe('medium');
	});

	it('Changed only hides fields and cards with nothing stored', async () => {
		mount({
			mode: 'edit',
			preset: preset({ handbrake_settings: { common: {}, encoders: { x264: { VideoTune: 'film' } } } })
		});
		await ready();
		await openTab('Video');
		await fireEvent.click(screen.getByLabelText('Changed only'));
		expect(screen.queryByLabelText('Rate control mode')).not.toBeInTheDocument();
		expect(screen.getByRole('region', { name: 'x264' })).toBeInTheDocument();
		expect(screen.queryByRole('region', { name: 'NVIDIA H.264' })).not.toBeInTheDocument();
	});

	it('Changed only drops the All encoders heading when no common video key is stored', async () => {
		mount({
			mode: 'edit',
			preset: preset({ handbrake_settings: { common: {}, encoders: { x264: { VideoTune: 'film' } } } })
		});
		await ready();
		await openTab('Video');
		await fireEvent.click(screen.getByLabelText('Changed only'));
		expect(screen.queryByRole('heading', { name: 'All encoders' })).not.toBeInTheDocument();
		expect(screen.getByRole('heading', { name: 'Per encoder' })).toBeInTheDocument();
	});

	async function filterBy(text: string) {
		await fireEvent.input(screen.getByPlaceholderText('Filter settings'), { target: { value: text } });
	}
	const fieldLabels = (el: HTMLElement) =>
		Array.from(el.querySelectorAll('label.field-label')).map((l) => l.textContent);

	it('filtering by "track" shows only matching inputs, inside each audio track too, and nothing on Video', async () => {
		const AudioList = [{ AudioEncoder: 'av_aac' }, { AudioEncoder: 'ac3' }];
		mount({ mode: 'edit', preset: preset({ handbrake_settings: { common: { AudioList }, encoders: {} } }) });
		await ready();
		await filterBy('track');
		expect(screen.getByRole('tab', { name: /^Audio/ })).toHaveAttribute('aria-selected', 'true');
		expect(screen.getByRole('tab', { name: /^Audio/ })).toHaveTextContent('9');
		expect(screen.getByLabelText('Pass through track names')).toBeInTheDocument();
		expect(screen.queryByLabelText('Fallback encoder')).not.toBeInTheDocument();
		for (const n of [1, 2]) {
			expect(fieldLabels(screen.getByRole('region', { name: `Audio track ${n}` }))).toEqual([
				'Use quality instead of bitrate',
				'Gain (dB)',
				'Dynamic range compression'
			]);
		}
		await openTab('Video');
		expect(screen.getByRole('tab', { name: /^Video/ })).toHaveTextContent('0');
		expect(screen.queryByRole('heading', { name: 'All encoders' })).not.toBeInTheDocument();
		expect(screen.queryByRole('heading', { name: 'Per encoder' })).not.toBeInTheDocument();
		expect(screen.queryByRole('region', { name: 'x264' })).not.toBeInTheDocument();
		expect(screen.queryByText(/do not apply to AMD|AMD devices encode/)).not.toBeInTheDocument();
	});

	it('filtering by "gain" shows each track with its gain only', async () => {
		const AudioList = [{ AudioEncoder: 'av_aac' }, { AudioEncoder: 'ac3' }];
		mount({ mode: 'edit', preset: preset({ handbrake_settings: { common: { AudioList }, encoders: {} } }) });
		await ready();
		await filterBy('gain');
		expect(screen.getByRole('tab', { name: /^Audio/ })).toHaveTextContent('2');
		for (const n of [1, 2]) {
			expect(fieldLabels(screen.getByRole('region', { name: `Audio track ${n}` }))).toEqual(['Gain (dB)']);
		}
	});

	it('filtering by "preset" shows only the encoder preset inside each card', async () => {
		mount({ mode: 'edit', preset: preset() });
		await ready();
		await openTab('Video');
		await filterBy('preset');
		const x264 = await screen.findByRole('region', { name: 'x264' });
		expect(fieldLabels(x264)).toEqual(['Encoder preset']);
		expect(fieldLabels(screen.getByRole('region', { name: 'NVIDIA H.264' }))).toEqual(['Encoder preset']);
		expect(screen.queryByRole('heading', { name: 'All encoders' })).not.toBeInTheDocument();
		expect(screen.getByRole('heading', { name: 'Per encoder' })).toBeInTheDocument();
		expect(screen.getByRole('tab', { name: /^Video/ })).toHaveTextContent('2');
	});

	it('counts a collapsed card once Set values anyway opens it', async () => {
		mount({ mode: 'edit', preset: preset() });
		await ready();
		await openTab('Video');
		await filterBy('preset');
		const qsv = await screen.findByRole('region', { name: 'qsv_h264' });
		expect(screen.getByRole('tab', { name: /^Video/ })).toHaveTextContent('2');
		await fireEvent.click(within(qsv).getByRole('button', { name: 'Set values anyway' }));
		expect(fieldLabels(screen.getByRole('region', { name: 'qsv_h264' }))).toEqual(['Encoder preset']);
		expect(screen.getByRole('tab', { name: /^Video/ })).toHaveTextContent('3');
	});

	it('hides a gated field that holds a value, and still saves the value', async () => {
		vi.mocked(updateTranscodePreset).mockResolvedValue(preset());
		const common = { VideoQualityType: 2, VideoAvgBitrate: 5000 };
		mount({ mode: 'edit', preset: preset({ handbrake_settings: { common, encoders: {} } }) });
		await ready();
		await openTab('Video');
		expect(screen.queryByLabelText('Average bitrate (kbit/s)')).not.toBeInTheDocument();
		expect(screen.queryByLabelText('Multi-pass encoding')).not.toBeInTheDocument();
		await save();
		await waitFor(() => expect(updateTranscodePreset).toHaveBeenCalled());
		expect(vi.mocked(updateTranscodePreset).mock.calls[0][1].handbrake_settings?.common?.VideoAvgBitrate).toBe(5000);
	});

	it('the Audio tab edits the output tracks', async () => {
		vi.mocked(updateTranscodePreset).mockResolvedValue(preset());
		mount({ mode: 'edit', preset: preset() });
		await ready();
		await openTab('Audio');
		await fireEvent.click(screen.getByRole('button', { name: /add track/i }));
		await save();
		await waitFor(() => expect(updateTranscodePreset).toHaveBeenCalled());
		const body = vi.mocked(updateTranscodePreset).mock.calls[0][1];
		expect(Array.isArray(body.handbrake_settings?.common?.AudioList)).toBe(true);
	});

	it('the Audio tab starts from the base preset tracks', async () => {
		vi.mocked(fetchBuiltinPreset).mockResolvedValue({ AudioList: [{ AudioEncoder: 'av_aac' }] });
		mount({ mode: 'edit', preset: preset({ preset_ref: 'Fast 1080p30' }) });
		await ready();
		await openTab('Audio');
		expect(await screen.findByRole('region', { name: 'Audio track 1' })).toBeInTheDocument();
	});
});

describe('editing and saving', () => {
	it('creates a new preset with its settings and hands it to onsaved', async () => {
		const saved = preset({ id: 't9' });
		vi.mocked(createTranscodePreset).mockResolvedValue(saved);
		const { onsaved } = mount({});
		await ready();
		await fireEvent.input(screen.getByTestId('tp-name'), { target: { value: 'New one' } });
		await openTab('Chapters');
		await fireEvent.click(screen.getByLabelText('Create chapter markers'));
		await save();
		await waitFor(() => expect(onsaved).toHaveBeenCalledWith(saved));
		expect(createTranscodePreset).toHaveBeenCalledWith(
			expect.objectContaining({ name: 'New one', media_type: 'movie', handbrake_settings: expect.anything() })
		);
		expect(vi.mocked(createTranscodePreset).mock.calls[0][0].handbrake_settings?.common).toHaveProperty(
			'ChapterMarkers'
		);
	});

	it('Save without a name makes no call, marks the name and focuses it; typing a name clears the mark', async () => {
		mount({});
		await ready();
		expect(screen.getByRole('button', { name: 'Save' })).not.toBeDisabled();
		await save();
		const name = screen.getByTestId('tp-name');
		await waitFor(() => expect(document.activeElement).toBe(name));
		expect(createTranscodePreset).not.toHaveBeenCalled();
		expect(name).toHaveAttribute('aria-invalid', 'true');
		expect(name).toHaveAttribute('aria-describedby', 'tp-name-error');
		expect(document.getElementById('tp-name-error')).toHaveTextContent('Name is required');
		await fireEvent.input(name, { target: { value: 'Named' } });
		expect(name).not.toHaveAttribute('aria-invalid');
		expect(screen.queryByText('Name is required')).toBeNull();
	});

	it('offers Clone on a read-only preset only when a clone handler is given', async () => {
		const builtin = preset({ is_builtin: true });
		const onclone = vi.fn();
		mount({ mode: 'view', preset: builtin, onclone });
		await fireEvent.click(screen.getByRole('button', { name: 'Clone' }));
		expect(onclone).toHaveBeenCalledWith(builtin);
		cleanup();
		mount({ mode: 'view', preset: builtin });
		expect(screen.queryByRole('button', { name: 'Clone' })).not.toBeInTheDocument();
	});

	it('does not save when the form is submitted on a read-only preset', async () => {
		mount({ mode: 'view', preset: preset({ is_builtin: true }) });
		await ready();
		await fireEvent.submit(document.querySelector('form') as HTMLFormElement);
		expect(createTranscodePreset).not.toHaveBeenCalled();
		expect(updateTranscodePreset).not.toHaveBeenCalled();
	});

	it('does not save when the form is submitted without a name', async () => {
		mount({});
		await ready();
		await fireEvent.submit(document.querySelector('form') as HTMLFormElement);
		expect(createTranscodePreset).not.toHaveBeenCalled();
	});

	it('sends handbrake_settings null once every value is reset (Review Focus 2)', async () => {
		vi.mocked(updateTranscodePreset).mockResolvedValue(preset());
		mount({
			mode: 'edit',
			preset: preset({ handbrake_settings: { common: { ChapterMarkers: false }, encoders: {} } })
		});
		await ready();
		await openTab('Chapters');
		await fireEvent.click(screen.getByRole('button', { name: 'Reset' }));
		await save();
		await waitFor(() => expect(updateTranscodePreset).toHaveBeenCalled());
		expect(vi.mocked(updateTranscodePreset).mock.calls[0]).toEqual([
			't1',
			expect.objectContaining({ handbrake_settings: null })
		]);
	});

	it('asks for a base preset or a setting instead of saving a profile with neither', async () => {
		mount({ mode: 'edit', preset: preset({ preset_ref: null }) });
		await ready();
		expect(screen.queryByText(MISSING_BASE)).toBeNull();
		await save();
		expect(await screen.findByText(MISSING_BASE)).toBeInTheDocument();
		expect(document.activeElement).toBe(screen.getByTestId('tp-preset-ref'));
		expect(updateTranscodePreset).not.toHaveBeenCalled();
	});

	it('an encoder change drops blocks the new encoder cannot reach (Review Focus 4)', async () => {
		vi.mocked(updateTranscodePreset).mockResolvedValue(preset());
		const settings = { common: {}, encoders: { x264: { VideoTune: 'film' }, x265: { VideoTune: 'grain' } } };
		mount({ mode: 'edit', preset: preset({ preset_ref: null, handbrake_settings: settings }) });
		await ready();
		const encoder = screen.getByTestId('tp-encoder');
		await waitFor(() => expect(encoder.querySelector('option[value="any_h265"]')).not.toBeNull());
		await fireEvent.change(encoder, { target: { value: 'any_h265' } });
		await save();
		await waitFor(() => expect(updateTranscodePreset).toHaveBeenCalled());
		expect(vi.mocked(updateTranscodePreset).mock.calls[0][1].handbrake_settings).toEqual({
			common: {},
			encoders: { x265: { VideoTune: 'grain' } }
		});
	});

	it('a new base drops the blocks the preset encoder no longer reaches', async () => {
		vi.mocked(updateTranscodePreset).mockResolvedValue(preset());
		vi.mocked(fetchBuiltinPreset).mockResolvedValue({ VideoEncoder: 'x265_10bit' });
		const settings = { common: {}, encoders: { x264: { VideoTune: 'film' }, x265: { VideoTune: 'grain' } } };
		mount({ mode: 'edit', preset: preset({ encoder: 'preset', handbrake_settings: settings }) });
		await ready();
		await fireEvent.change(screen.getByTestId('tp-preset-ref'), { target: { value: 'H.265 MKV 1080p30' } });
		await waitFor(() => expect(fetchBuiltinPreset).toHaveBeenCalledWith('H.265 MKV 1080p30'));
		await save();
		await waitFor(() => expect(updateTranscodePreset).toHaveBeenCalled());
		expect(vi.mocked(updateTranscodePreset).mock.calls[0][1].handbrake_settings).toEqual({
			common: {},
			encoders: { x265: { VideoTune: 'grain' } }
		});
	});

	it('edits and resets a per-encoder value', async () => {
		vi.mocked(updateTranscodePreset).mockResolvedValue(preset());
		mount({
			mode: 'edit',
			preset: preset({ handbrake_settings: { common: {}, encoders: { x264: { VideoOptionExtra: 'a' } } } })
		});
		await ready();
		await openTab('Video');
		const card = screen.getByRole('region', { name: 'x264' });
		await fireEvent.click(within(card).getByRole('button', { name: 'Reset' }));
		await fireEvent.change(within(card).getByLabelText('Extra encoder options'), { target: { value: 'b' } });
		await save();
		await waitFor(() => expect(updateTranscodePreset).toHaveBeenCalled());
		expect(vi.mocked(updateTranscodePreset).mock.calls[0][1].handbrake_settings?.encoders).toEqual({
			x264: { VideoOptionExtra: 'b' }
		});
	});

	it('a 422 with issues marks the fields and keeps the sidebar open', async () => {
		const issues = [
			{ key: 'ChapterMarkers', encoder: null, code: 'wrong_type' as const, message: 'Must be a boolean' },
			{ key: 'handbrake_settings', encoder: null, code: 'engine_ignores_settings' as const, message: 'Ignored' }
		];
		vi.mocked(updateTranscodePreset).mockRejectedValue(new ApiError(422, 'API 422', { detail: { issues } }));
		const { onsaved } = mount({ mode: 'edit', preset: preset() });
		await ready();
		await save();
		expect(await screen.findByText('Fix the marked settings and save again.')).toBeInTheDocument();
		expect(screen.getByText('Ignored')).toBeInTheDocument();
		await openTab('Chapters');
		expect(screen.getByText('Must be a boolean')).toBeInTheDocument();
		expect(onsaved).not.toHaveBeenCalled();
		expect(screen.getByRole('dialog', { name: 'Edit transcode preset' })).toBeInTheDocument();
	});

	it('a 422 with an issue on the Video tab opens that tab and focuses the field', async () => {
		const issues = [
			{ key: 'PictureTopCrop', encoder: null, code: 'out_of_range' as const, message: 'Hidden' },
			{ key: 'VideoFramerate', encoder: null, code: 'not_in_list' as const, message: 'No such rate' }
		];
		vi.mocked(updateTranscodePreset).mockRejectedValue(new ApiError(422, 'API 422', { detail: { issues } }));
		mount({ mode: 'edit', preset: preset() });
		await ready();
		expect(screen.getByRole('tab', { name: /^Summary/ })).toHaveAttribute('aria-selected', 'true');
		await save();
		const field = await waitFor(() => {
			const el = document.getElementById('tunable-VideoFramerate');
			expect(document.activeElement).toBe(el);
			return el as HTMLElement;
		});
		expect(screen.getByRole('tab', { name: /^Video/ })).toHaveAttribute('aria-selected', 'true');
		expect(field).toHaveAttribute('aria-invalid', 'true');
		expect(field).toHaveAttribute('aria-describedby', 'tunable-VideoFramerate-error');
		expect(document.getElementById('tunable-VideoFramerate-error')).toHaveTextContent('No such rate');
		// The hidden field's issue stays in the banner.
		expect(document.querySelector('.preset-sidebar-issues')).toHaveTextContent('Top crop: Hidden');
	});

	it('a 422 on an encoder card field opens the Video tab and focuses it inside the card', async () => {
		const issues = [{ key: 'VideoOptionExtra', encoder: 'x264', code: 'wrong_type' as const, message: 'Bad options' }];
		vi.mocked(updateTranscodePreset).mockRejectedValue(new ApiError(422, 'API 422', { detail: { issues } }));
		mount({ mode: 'edit', preset: preset() });
		await ready();
		await save();
		const card = await screen.findByRole('region', { name: 'x264' });
		const field = within(card).getByLabelText('Extra encoder options');
		await waitFor(() => expect(document.activeElement).toBe(field));
		expect(field).toHaveAttribute('aria-invalid', 'true');
	});

	it('a 422 on the base preset focuses it in the preset block without changing tab', async () => {
		const issues = [{ key: 'preset_ref', encoder: null, code: 'not_in_list' as const, message: 'No such preset' }];
		vi.mocked(updateTranscodePreset).mockRejectedValue(new ApiError(422, 'API 422', { detail: { issues } }));
		mount({ mode: 'edit', preset: preset({ preset_ref: 'Gone 1080p' }) });
		await ready();
		await save();
		const ref = screen.getByTestId('tp-preset-ref');
		await waitFor(() => expect(document.activeElement).toBe(ref));
		expect(ref).toHaveAttribute('aria-invalid', 'true');
		expect(ref).toHaveAttribute('aria-describedby', 'tp-preset-ref-error');
		expect(document.getElementById('tp-preset-ref-error')).toHaveTextContent('No such preset');
		expect(screen.getByRole('tab', { name: /^Summary/ })).toHaveAttribute('aria-selected', 'true');
	});

	it('a 422 on the name shows its message under the name and focuses it', async () => {
		const issues = [{ key: 'name', encoder: null, code: 'wrong_type' as const, message: 'Name taken' }];
		vi.mocked(updateTranscodePreset).mockRejectedValue(new ApiError(422, 'API 422', { detail: { issues } }));
		mount({ mode: 'edit', preset: preset() });
		await ready();
		await save();
		const name = screen.getByTestId('tp-name');
		await waitFor(() => expect(document.activeElement).toBe(name));
		expect(name).toHaveAttribute('aria-invalid', 'true');
		expect(name).toHaveAttribute('aria-describedby', 'tp-name-error');
		expect(document.getElementById('tp-name-error')).toHaveTextContent('Name taken');
	});

	it('a 422 on the whole audio track list opens the Audio tab and focuses the list', async () => {
		const issues = [{ key: 'AudioList', encoder: null, code: 'wrong_type' as const, message: 'Too many tracks' }];
		vi.mocked(updateTranscodePreset).mockRejectedValue(new ApiError(422, 'API 422', { detail: { issues } }));
		mount({ mode: 'edit', preset: preset() });
		await ready();
		await save();
		const list = await screen.findByRole('group', { name: 'Audio tracks' });
		await waitFor(() => expect(document.activeElement).toBe(list));
		expect(screen.getByRole('tab', { name: /^Audio/ })).toHaveAttribute('aria-selected', 'true');
		expect(list).toHaveAttribute('aria-invalid', 'true');
		expect(document.getElementById('tunable-AudioList-error')).toHaveTextContent('Too many tracks');
	});

	it('a 422 whose issues no input shows focuses the banner and leaves the tab alone', async () => {
		const issues = [
			{ key: 'handbrake_settings', encoder: null, code: 'engine_ignores_settings' as const, message: 'Ignored' }
		];
		vi.mocked(updateTranscodePreset).mockRejectedValue(new ApiError(422, 'API 422', { detail: { issues } }));
		mount({ mode: 'edit', preset: preset() });
		await ready();
		await save();
		const banner = await screen.findByRole('list', { name: 'Settings issues not shown below' });
		expect(banner).toHaveTextContent('Ignored');
		await waitFor(() => expect(document.activeElement).toBe(banner));
		expect(screen.getByRole('tab', { name: /^Summary/ })).toHaveAttribute('aria-selected', 'true');
	});

	it('a 422 clears a filter that hides the field, then focuses it', async () => {
		const issues = [{ key: 'VideoFramerate', encoder: null, code: 'not_in_list' as const, message: 'No such rate' }];
		vi.mocked(updateTranscodePreset).mockRejectedValue(new ApiError(422, 'API 422', { detail: { issues } }));
		mount({ mode: 'edit', preset: preset() });
		await ready();
		const box = screen.getByLabelText('Filter settings') as HTMLInputElement;
		await fireEvent.input(box, { target: { value: 'gain' } });
		expect(document.getElementById('tunable-VideoFramerate')).toBeNull();
		await save();
		await waitFor(() => expect(document.activeElement).toBe(document.getElementById('tunable-VideoFramerate')));
		expect(box.value).toBe('');
	});

	it('a 422 clears Changed only when it hides an inherited field, then focuses it', async () => {
		const issues = [{ key: 'VideoFramerate', encoder: null, code: 'not_in_list' as const, message: 'No such rate' }];
		vi.mocked(updateTranscodePreset).mockRejectedValue(new ApiError(422, 'API 422', { detail: { issues } }));
		mount({ mode: 'edit', preset: preset() });
		await ready();
		const changed = screen.getByLabelText('Changed only') as HTMLInputElement;
		await fireEvent.click(changed);
		await save();
		await waitFor(() => expect(document.activeElement).toBe(document.getElementById('tunable-VideoFramerate')));
		expect(changed.checked).toBe(false);
	});

	it('a 422 on an encoder bit depth opens the Video tab and focuses the marked select', async () => {
		const issues = [{ key: 'bit_depth', encoder: 'x264', code: 'not_in_list' as const, message: 'No such depth' }];
		vi.mocked(updateTranscodePreset).mockRejectedValue(new ApiError(422, 'API 422', { detail: { issues } }));
		const handbrake_settings = { common: {}, encoders: { x264: { bit_depth: 12 } } };
		mount({ mode: 'edit', preset: preset({ handbrake_settings }) });
		await ready();
		await save();
		const card = await screen.findByRole('region', { name: 'x264' });
		const depth = within(card).getByLabelText('Bit depth');
		await waitFor(() => expect(document.activeElement).toBe(depth));
		expect(depth).toHaveAttribute('aria-invalid', 'true');
		expect(document.getElementById('x264-bit-depth-error')).toHaveTextContent('No such depth');
		expect(document.querySelector('.preset-sidebar-issues')).toBeNull();
	});

	it('a 422 focuses the first issue in form order, not the order the backend lists them', async () => {
		const issues = [
			{ key: 'VideoFramerate', encoder: null, code: 'not_in_list' as const, message: 'No such rate' },
			{ key: 'name', encoder: null, code: 'wrong_type' as const, message: 'Name taken' }
		];
		vi.mocked(updateTranscodePreset).mockRejectedValue(new ApiError(422, 'API 422', { detail: { issues } }));
		mount({ mode: 'edit', preset: preset() });
		await ready();
		await save();
		await waitFor(() => expect(document.activeElement).toBe(screen.getByTestId('tp-name')));
		expect(screen.getByRole('tab', { name: /^Summary/ })).toHaveAttribute('aria-selected', 'true');
	});

	it('lists an issue on a field another setting hides in the banner, named by its label', async () => {
		const issues = [{ key: 'PictureTopCrop', encoder: null, code: 'out_of_range' as const, message: 'Too large' }];
		const handbrake_settings = { common: { PictureCropMode: 0, PictureTopCrop: 9999 }, encoders: {} };
		mount({ mode: 'edit', preset: preset({ handbrake_settings, issues }) });
		await ready();
		const banner = document.querySelector('.preset-sidebar-issues') as HTMLElement;
		expect(banner).toHaveTextContent('Top crop: Too large');
		expect(banner.closest('.alert')).toHaveClass('alert-warning');
		expect(banner.closest('.alert')?.querySelector('svg')).toHaveAttribute('data-icon', 'warning');
		await openTab('Dimensions');
		expect(screen.queryByLabelText('Top crop')).not.toBeInTheDocument();
	});

	it('keeps an issue on a rendered field out of the banner', async () => {
		const issues = [{ key: 'PictureTopCrop', encoder: null, code: 'out_of_range' as const, message: 'Too large' }];
		const handbrake_settings = { common: { PictureCropMode: 3, PictureTopCrop: 9999 }, encoders: {} };
		mount({ mode: 'edit', preset: preset({ handbrake_settings, issues }) });
		await ready();
		expect(document.querySelector('.preset-sidebar-issues')).toBeNull();
	});

	it('shows the read-time issues of the preset', async () => {
		const issues = [{ key: 'preset_ref', encoder: null, code: 'not_in_list' as const, message: 'No such preset' }];
		mount({ mode: 'edit', preset: preset({ preset_ref: 'Gone 1080p', issues }) });
		expect(await screen.findByText('No such preset')).toBeInTheDocument();
	});

	it('another failure shows a banner and keeps the earlier issues', async () => {
		vi.mocked(updateTranscodePreset).mockRejectedValue(new ApiError(409, 'Name taken', null));
		mount({ mode: 'edit', preset: preset() });
		await ready();
		await save();
		const banner = (await screen.findByText('Name taken')).closest('.banner')!;
		expect(banner).toHaveClass('banner-danger');
		expect(banner).toHaveAttribute('role', 'alert');
		expect(banner.querySelector('svg')).toHaveAttribute('data-icon', 'error-circle');
		expect(banner.querySelector('.banner-actions')).toBeNull();
		expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
	});

	it('a 503 on save offers Retry, which refreshes the schema', async () => {
		vi.mocked(refreshHandbrakeSchema).mockResolvedValue({ ok: true, error: null });
		vi.mocked(updateTranscodePreset).mockRejectedValue(new ApiError(503, 'No HandBrake schema loaded yet', null));
		mount({ mode: 'edit', preset: preset() });
		await ready();
		await save();
		expect(await screen.findByText('No HandBrake schema loaded yet')).toBeInTheDocument();
		const retry = screen.getByRole('button', { name: 'Retry' });
		expect(retry).toHaveClass('btn');
		expect(retry.parentElement).toHaveClass('banner-actions');
		await fireEvent.click(retry);
		await waitFor(() => expect(refreshHandbrakeSchema).toHaveBeenCalled());
	});

	it('shows Saving... while the save runs', async () => {
		vi.mocked(updateTranscodePreset).mockReturnValue(new Promise(() => {}));
		mount({ mode: 'edit', preset: preset() });
		await save();
		expect(screen.getByRole('button', { name: 'Saving...' })).toBeDisabled();
	});
});

describe('no schema loaded', () => {
	it('shows the message and a Retry that refreshes, while the preset block still works', async () => {
		vi.mocked(fetchHandbrakeSchema).mockRejectedValue(new ApiError(503, 'No HandBrake schema loaded yet', null));
		vi.mocked(refreshHandbrakeSchema).mockResolvedValue({ ok: true, error: null });
		mount({ mode: 'edit', preset: preset() });
		expect(await screen.findByText('No HandBrake schema loaded yet')).toBeInTheDocument();
		expect(screen.getByTestId('tp-preset-ref').tagName).toBe('INPUT');
		vi.mocked(fetchHandbrakeSchema).mockResolvedValue(schema);
		await fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
		await waitFor(() => expect(refreshHandbrakeSchema).toHaveBeenCalled());
		await ready();
	});

	it('does not reload a schema the store already has', async () => {
		await handbrakeSchema.load();
		mount({ mode: 'edit', preset: preset() });
		await ready();
		expect(fetchHandbrakeSchema).toHaveBeenCalledTimes(1);
	});
});

describe('footer', () => {
	it('shows usage and the CPU note only with the host note', async () => {
		mount({ mode: 'edit', usage: 2, preset: preset({ host_notes: ['encodes_on_cpu_here'] }) });
		expect(screen.getByText('Used by 2 sessions')).toBeInTheDocument();
		expect(screen.getByText('Encodes on CPU on this host: no verified non-AMD GPU for this codec')).toBeInTheDocument();
	});

	it('has no note without it', () => {
		mount({ mode: 'edit', usage: 1, preset: preset() });
		expect(screen.getByText('Used by 1 session')).toBeInTheDocument();
		expect(screen.queryByText(/Encodes on CPU on this host/)).not.toBeInTheDocument();
	});
});

describe('import', () => {
	async function openImport() {
		await ready();
		await fireEvent.click(screen.getByRole('button', { name: 'Import preset' }));
		await fireEvent.input(screen.getByLabelText('Preset JSON'), { target: { value: '{}' } });
	}

	it('draws no footer strip while importing, and brings it back after Cancel', async () => {
		mount({});
		await openImport();
		expect(screen.queryByTestId('editor-sidebar-footer')).not.toBeInTheDocument();
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
		expect(await screen.findByTestId('editor-sidebar-footer')).toBeInTheDocument();
	});

	it('Cancel on step 1 returns to the tabs unchanged', async () => {
		mount({});
		await openImport();
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
		expect(await screen.findByRole('tablist')).toBeInTheDocument();
		expect(screen.getByLabelText('Name')).toHaveValue('');
	});

	it('Use these settings fills the draft without saving, and Save then creates it', async () => {
		vi.mocked(parseHandbrakeImport).mockResolvedValue(plexImport as never);
		vi.mocked(createTranscodePreset).mockResolvedValue(preset());
		const { onsaved } = mount({});
		await openImport();
		await fireEvent.click(screen.getByRole('button', { name: 'Import' }));
		await fireEvent.click(await screen.findByRole('button', { name: 'Use these settings' }));
		expect(await screen.findByRole('tablist')).toBeInTheDocument();
		expect(screen.getByLabelText('Name')).toHaveValue('Custom_Plex_720p');
		expect(createTranscodePreset).not.toHaveBeenCalled();
		await save();
		await waitFor(() => expect(onsaved).toHaveBeenCalled());
		const body = vi.mocked(createTranscodePreset).mock.calls[0][0];
		expect(body).toMatchObject({ name: 'Custom_Plex_720p', container: 'mkv', encoder: 'any_h264', imported: true });
		expect(body.handbrake_settings?.encoders?.nvenc_h264).toMatchObject({ VideoPreset: 'slower' });
	});

	it('saves a converted export (an AMD VCE one) as not imported', async () => {
		const first = (plexImport as { presets: { proposal: object }[] }).presets[0];
		const converted = {
			...plexImport,
			presets: [{ ...first, proposal: { ...first.proposal, imported: false } }]
		};
		vi.mocked(parseHandbrakeImport).mockResolvedValue(converted as never);
		vi.mocked(createTranscodePreset).mockResolvedValue(preset());
		mount({});
		await openImport();
		await fireEvent.click(screen.getByRole('button', { name: 'Import' }));
		await fireEvent.click(await screen.findByRole('button', { name: 'Use these settings' }));
		await screen.findByRole('tablist');
		await save();
		await waitFor(() => expect(createTranscodePreset).toHaveBeenCalled());
		expect(vi.mocked(createTranscodePreset).mock.calls[0][0].imported).toBe(false);
	});
});

const BEHAVIOUR_FIELD = (key: string, label: string, values: string[], labels: Record<string, string>) => ({
	key,
	group: 'Transcoding',
	tier: 'operator',
	label,
	help: '',
	type: 'enum',
	editable: true,
	enum_values: values,
	enum_labels: labels
});
const TRANSCODING_GROUP = {
	name: 'Transcoding',
	fields: [
		BEHAVIOUR_FIELD('transcode_deinterlace', 'Deinterlacing', ['auto', 'always', 'off'], {
			auto: 'Automatic',
			always: 'Always',
			off: 'Off'
		}),
		BEHAVIOUR_FIELD('transcode_hw_decode', 'Hardware decoding', ['auto', 'off'], { auto: 'Automatic', off: 'Off' }),
		BEHAVIOUR_FIELD('transcode_ten_bit', '10-bit on a GPU without 10-bit', ['allow_8bit', 'require_10bit'], {
			allow_8bit: 'Encode at 8-bit',
			require_10bit: 'Wait for a 10-bit encoder'
		}),
		BEHAVIOUR_FIELD('transcode_language_lists', 'Language lists', ['fill', 'leave'], {
			fill: 'Fill with preferences',
			leave: 'Leave as set'
		})
	]
};
const GLOBALS = {
	transcode_deinterlace: 'auto',
	transcode_hw_decode: 'off',
	transcode_ten_bit: 'allow_8bit',
	transcode_language_lists: 'fill'
};

function mountWithGlobals(p: TranscodePresetView | null, mode: 'new' | 'edit' | 'view' = 'new') {
	const onsaved = vi.fn();
	renderComponent(PresetSidebar, {
		props: {
			preset: p,
			mode,
			usage: 0,
			onclose: vi.fn(),
			onsaved,
			transcodingGroup: TRANSCODING_GROUP,
			config: GLOBALS
		}
	});
	return { onsaved };
}

describe('automatic changes', () => {
	it('offers Inherit with the current global value first on each select', async () => {
		mountWithGlobals(null);
		await ready();
		const deinterlace = screen.getByLabelText('Deinterlacing') as HTMLSelectElement;
		const hwDecode = screen.getByLabelText('Hardware decoding') as HTMLSelectElement;
		expect(within(deinterlace).getAllByRole('option')[0]).toHaveTextContent('Inherit (Automatic)');
		expect(within(hwDecode).getAllByRole('option')[0]).toHaveTextContent('Inherit (Off)');
		expect(deinterlace.value).toBe('');
		expect(hwDecode.value).toBe('');
	});

	it('saves the chosen value and null for the select left on Inherit', async () => {
		vi.mocked(createTranscodePreset).mockResolvedValue(preset());
		mountWithGlobals(null);
		await ready();
		await fireEvent.input(screen.getByTestId('tp-name'), { target: { value: 'N' } });
		await fireEvent.change(screen.getByTestId('tp-preset-ref'), { target: { value: 'H.264 MKV 1080p30' } });
		await fireEvent.change(screen.getByLabelText('Deinterlacing'), { target: { value: 'always' } });
		await save();
		await waitFor(() => expect(createTranscodePreset).toHaveBeenCalled());
		expect(vi.mocked(createTranscodePreset).mock.calls[0][0].behaviours).toEqual({
			deinterlace: 'always',
			hw_decode: null,
			ten_bit: null,
			language_lists: null
		});
	});

	it('saves a 10-bit override alongside the untouched Inherit selects', async () => {
		vi.mocked(createTranscodePreset).mockResolvedValue(preset());
		mountWithGlobals(null);
		await ready();
		await fireEvent.input(screen.getByTestId('tp-name'), { target: { value: 'N' } });
		await fireEvent.change(screen.getByTestId('tp-preset-ref'), { target: { value: 'H.264 MKV 1080p30' } });
		expect(within(screen.getByLabelText('Language lists')).getAllByRole('option')[0]).toHaveTextContent(
			'Inherit (Fill with preferences)'
		);
		await fireEvent.change(screen.getByLabelText('10-bit on a GPU without 10-bit'), {
			target: { value: 'require_10bit' }
		});
		await save();
		await waitFor(() => expect(createTranscodePreset).toHaveBeenCalled());
		expect(vi.mocked(createTranscodePreset).mock.calls[0][0].behaviours).toEqual({
			deinterlace: null,
			hw_decode: null,
			ten_bit: 'require_10bit',
			language_lists: null
		});
	});

	it('saves null when a stored choice goes back to Inherit', async () => {
		vi.mocked(updateTranscodePreset).mockResolvedValue(preset());
		mountWithGlobals(preset({ behaviours: { deinterlace: 'always', hw_decode: 'off' } }), 'edit');
		await ready();
		await fireEvent.change(screen.getByLabelText('Deinterlacing'), { target: { value: '' } });
		await save();
		await waitFor(() => expect(updateTranscodePreset).toHaveBeenCalled());
		expect(vi.mocked(updateTranscodePreset).mock.calls[0][1].behaviours).toMatchObject({
			deinterlace: null,
			hw_decode: 'off'
		});
	});

	it('saves the hardware-decoding choice on its own, with deinterlacing left on Inherit', async () => {
		vi.mocked(createTranscodePreset).mockResolvedValue(preset());
		mountWithGlobals(null);
		await ready();
		await fireEvent.input(screen.getByTestId('tp-name'), { target: { value: 'N' } });
		await fireEvent.change(screen.getByTestId('tp-preset-ref'), { target: { value: 'H.264 MKV 1080p30' } });
		await fireEvent.change(screen.getByLabelText('Hardware decoding'), { target: { value: 'off' } });
		await save();
		await waitFor(() => expect(createTranscodePreset).toHaveBeenCalled());
		expect(vi.mocked(createTranscodePreset).mock.calls[0][0].behaviours).toEqual({
			deinterlace: null,
			hw_decode: 'off',
			ten_bit: null,
			language_lists: null
		});
	});

	it('shows the stored choice and is read-only on a built-in preset', async () => {
		mountWithGlobals(preset({ is_builtin: true, behaviours: { deinterlace: 'off', hw_decode: 'auto' } }), 'view');
		await ready();
		expect(screen.getByLabelText('Deinterlacing')).toHaveValue('off');
		expect(screen.getByLabelText('Deinterlacing')).toBeDisabled();
		expect(screen.getByLabelText('Hardware decoding')).toHaveValue('auto');
	});

	it('is left out for a pinned VAAPI encoder, and kept for an any_* encoder', async () => {
		mountWithGlobals(preset({ encoder: 'vaapi_h264' }), 'edit');
		await screen.findByTestId('tp-name');
		expect(screen.queryByLabelText('Deinterlacing')).not.toBeInTheDocument();
		cleanup();
		mountWithGlobals(preset({ encoder: 'any_h264' }), 'edit');
		await screen.findByTestId('tp-name');
		expect(screen.getByLabelText('Deinterlacing')).toBeInTheDocument();
	});

	it('is left out for a tool other than HandBrake', async () => {
		mountWithGlobals(preset({ tool: 'abcde' }), 'edit');
		await screen.findByTestId('tp-name');
		expect(screen.queryByLabelText('Deinterlacing')).not.toBeInTheDocument();
	});
});

describe('base preset per encoder', () => {
	it('lists the CPU base from preset_ref and each stored family base, read-only', async () => {
		mountWithGlobals(
			preset({
				preset_ref: 'Fast 1080p30',
				family_bases: { nvenc_h264: 'H.264 NVENC 1080p', qsv_h264: 'H.264 QSV 1080p' }
			}),
			'edit'
		);
		await ready();
		const list = screen.getByTestId('tp-family-bases');
		expect(within(list).getByText('CPU').nextElementSibling).toHaveTextContent('Fast 1080p30');
		expect(within(list).getByText('NVIDIA H.264').nextElementSibling).toHaveTextContent('H.264 NVENC 1080p');
		expect(within(list).getByText('qsv_h264').nextElementSibling).toHaveTextContent('H.264 QSV 1080p');
		expect(within(list).queryByRole('combobox')).not.toBeInTheDocument();
	});

	it('drops the stored bases once the base preset moves off the loaded one, and saves without them', async () => {
		vi.mocked(updateTranscodePreset).mockResolvedValue(preset());
		const stored = { nvenc_h265: 'H.265 NVENC 1080p' };
		mountWithGlobals(preset({ encoder: 'any_h265', preset_ref: 'H.265 MKV 1080p30', family_bases: stored }), 'edit');
		await ready();
		await fireEvent.change(screen.getByTestId('tp-preset-ref'), { target: { value: 'H.265 MKV 2160p60 4K' } });
		expect(screen.queryByTestId('tp-family-bases')).not.toBeInTheDocument();
		await fireEvent.change(screen.getByTestId('tp-preset-ref'), { target: { value: 'H.265 MKV 1080p30' } });
		expect(screen.getByTestId('tp-family-bases')).toBeInTheDocument();
		await fireEvent.change(screen.getByTestId('tp-preset-ref'), { target: { value: 'H.265 MKV 2160p60 4K' } });
		await save();
		await waitFor(() => expect(updateTranscodePreset).toHaveBeenCalled());
		expect(vi.mocked(updateTranscodePreset).mock.calls[0][1]).not.toHaveProperty('family_bases');
	});

	it('creates with null bases once the base preset moves off the source one', async () => {
		vi.mocked(createTranscodePreset).mockResolvedValue(preset());
		const source = preset({
			encoder: 'any_h265',
			preset_ref: 'H.265 MKV 1080p30',
			family_bases: { nvenc_h265: 'H.265 NVENC 1080p' }
		});
		mountWithGlobals(source, 'new');
		await ready();
		await fireEvent.change(screen.getByTestId('tp-preset-ref'), { target: { value: 'H.265 MKV 2160p60 4K' } });
		await save();
		await waitFor(() => expect(createTranscodePreset).toHaveBeenCalled());
		expect(vi.mocked(createTranscodePreset).mock.calls[0][0].family_bases).toBeNull();
	});

	it('says the CPU runs on HandBrake defaults when a profile with family bases has no base preset', async () => {
		mountWithGlobals(
			preset({
				encoder: 'any_h265',
				preset_ref: null,
				handbrake_settings: { common: { PictureWidth: 1280 }, encoders: {} },
				family_bases: { nvenc_h265: 'H.265 NVENC 1080p' }
			}),
			'edit'
		);
		await ready();
		const list = screen.getByTestId('tp-family-bases');
		expect(within(list).getByText('CPU').nextElementSibling).toHaveTextContent('None (HandBrake defaults)');
	});

	it('is left out when the preset has no family bases', async () => {
		mountWithGlobals(preset({ family_bases: null }), 'edit');
		await ready();
		expect(screen.queryByTestId('tp-family-bases')).not.toBeInTheDocument();
	});
});

describe('a base preset the encoder cannot run on', () => {
	const MISMATCH =
		'This base preset does not encode with the chosen encoder. Choose another base preset or encoder, or None.';
	const refSelect = () => screen.getByTestId('tp-preset-ref');
	const option = (name: string) => within(refSelect()).getByRole('option', { name });

	it('cannot be chosen', async () => {
		mount({ preset: preset({ encoder: 'any_h264' }), mode: 'edit' });
		await ready();
		expect(option('H.265 MKV 1080p30')).toBeDisabled();
		expect(option('H.264 MKV 1080p30')).toBeEnabled();
		expect(option('None (HandBrake defaults)')).toBeEnabled();
	});

	it('is marked as soon as the encoder changes, and Save focuses it instead of sending', async () => {
		mount({ preset: preset({ encoder: 'any_h264', preset_ref: 'H.264 MKV 1080p30' }), mode: 'edit' });
		await ready();
		expect(screen.queryByText(MISMATCH)).not.toBeInTheDocument();
		await waitFor(() => expect(screen.getByRole('option', { name: 'any_h265' })).toBeInTheDocument());
		await fireEvent.change(screen.getByTestId('tp-encoder'), { target: { value: 'any_h265' } });
		expect(screen.getByText(MISMATCH)).toBeInTheDocument();
		expect(refSelect()).toHaveValue('H.264 MKV 1080p30');
		await save();
		await waitFor(() => expect(refSelect()).toHaveFocus());
		expect(updateTranscodePreset).not.toHaveBeenCalled();
	});

	it('shows what the backend says about a stored one', async () => {
		const message = 'it cannot run. Delete it, then import it or create it again.';
		const stored = preset({
			encoder: 'any_h265',
			preset_ref: 'H.264 MKV 1080p30',
			issues: [{ key: 'preset_ref', encoder: null, code: 'no_base_for_family', message }]
		});
		mount({ preset: stored, mode: 'edit' });
		await ready();
		expect(screen.getByText(message)).toBeInTheDocument();
		expect(screen.queryByText(MISMATCH)).not.toBeInTheDocument();
	});
});

describe('imported profile', () => {
	it('does not mark an existing profile imported when a converted export is applied to it', async () => {
		vi.mocked(parseHandbrakeImport).mockResolvedValue(plexImport as never);
		mountWithGlobals(preset({ imported: false }), 'edit');
		await ready();
		await fireEvent.click(screen.getByRole('button', { name: 'Import preset' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Import' }));
		await fireEvent.click(await screen.findByRole('button', { name: 'Use these settings' }));
		await screen.findByRole('tablist');
		expect(screen.queryByTestId('tp-imported')).not.toBeInTheDocument();
	});

	it('shows an Imported badge only for an imported preset', async () => {
		mountWithGlobals(preset({ imported: true }), 'edit');
		await ready();
		expect(screen.getByTestId('tp-imported')).toHaveTextContent('Imported');
		cleanup();
		mountWithGlobals(preset({ imported: false }), 'edit');
		await ready();
		expect(screen.queryByTestId('tp-imported')).not.toBeInTheDocument();
	});
});

describe('leaving HandBrake', () => {
	it('sends family_bases null in the same save', async () => {
		vi.mocked(updateTranscodePreset).mockResolvedValue(preset());
		mountWithGlobals(preset({ family_bases: { nvenc_h264: 'H.264 NVENC 1080p' } }), 'edit');
		await ready();
		await fireEvent.change(screen.getByTestId('tp-tool'), { target: { value: 'abcde' } });
		await save();
		await waitFor(() => expect(updateTranscodePreset).toHaveBeenCalled());
		expect(vi.mocked(updateTranscodePreset).mock.calls[0][1].family_bases).toBeNull();
	});
});

describe('sharing a preset', () => {
	const file = { handbrake_version: '1.11.1', profile: { name: 'Movies' } };
	const exportButton = () => screen.getByRole('button', { name: 'Export' });

	it.each(['view', 'edit'] as const)('downloads the saved preset in %s mode', async (mode) => {
		vi.mocked(exportTranscodePreset).mockResolvedValue(file as never);
		mount({ mode, preset: preset() });
		await fireEvent.click(exportButton());
		await waitFor(() => expect(downloadJson).toHaveBeenCalledWith('Movies.arm-profile.json', file));
		expect(exportTranscodePreset).toHaveBeenCalledWith('t1');
	});

	it('says why an export failed', async () => {
		vi.mocked(exportTranscodePreset).mockRejectedValue(new ApiError(404, 'unknown transcode_preset_id: t1', null));
		mount({ mode: 'view', preset: preset() });
		await fireEvent.click(exportButton());
		expect(await screen.findByRole('alert')).toHaveTextContent('unknown transcode_preset_id: t1');
		expect(downloadJson).not.toHaveBeenCalled();
	});

	it('offers no Export for a preset that is not saved yet', () => {
		mount({ mode: 'new', preset: preset() });
		expect(screen.queryByRole('button', { name: 'Export' })).not.toBeInTheDocument();
	});

	it('saves an imported ARM preset as it was shared', async () => {
		const profile = {
			name: 'Shared',
			media_type: 'tv',
			tool: 'handbrake',
			preset_ref: 'H.264 MKV 1080p30',
			handbrake_settings: null,
			family_bases: { nvenc_h265: 'H.265 NVENC 1080p' },
			behaviours: { deinterlace: 'always', hw_decode: null, ten_bit: null, language_lists: null },
			imported: false,
			container: 'mp4',
			encoder: 'any_h264',
			extra_args: '--optimize'
		};
		const response = { handbrake_version: {}, presets: [], shared: { profile, warnings: [], issues: [] } };
		vi.mocked(parseHandbrakeImport).mockResolvedValue(response as never);
		vi.mocked(createTranscodePreset).mockResolvedValue(preset());
		mount({ mode: 'new' });
		await ready();
		await fireEvent.click(screen.getByRole('button', { name: 'Import preset' }));
		await fireEvent.input(screen.getByLabelText('Preset JSON'), { target: { value: '{}' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Import' }));
		await fireEvent.click(await screen.findByRole('button', { name: 'Use this preset' }));
		await ready();
		await save();
		await waitFor(() => expect(createTranscodePreset).toHaveBeenCalledWith(profile));
	});
});
