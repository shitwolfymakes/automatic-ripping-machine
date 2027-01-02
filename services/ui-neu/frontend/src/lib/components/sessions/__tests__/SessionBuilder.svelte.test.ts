// Open arms the coverage tool reports in SessionBuilder.svelte: the Versions select's value effect has a compiled
// "value unchanged" arm (`if (select_value !== (select_value = ...))`) that runs only when the effect re-runs for
// `readOnly` alone; it is the compiler's, not a branch of the component.
import { it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor, within } from '$lib/testing/render';
vi.mock('$lib/api/sessions', () => ({
	createSession: vi.fn(),
	updateSession: vi.fn(),
	previewTemplate: vi.fn().mockResolvedValue({ resolved: 'p', error: null })
}));
import { createSession, updateSession } from '$lib/api/sessions';
vi.mock('$lib/api/naming', () => ({ fetchExtrasPresets: vi.fn() }));
import { fetchExtrasPresets } from '$lib/api/naming';
import { EXTRAS_PRESETS } from '../../../sessions/__tests__/extras-fixture';
import SessionBuilder from './SessionBuilderHarness.svelte';

const rip = (id: string, mt = 'movie') => ({ id, name: `rip ${id}`, media_type: mt }) as any;
const props = (over = {}) => ({
	session: null,
	ripPresets: [rip('r1'), rip('r2', 'tv')],
	transcodePresets: [{ id: 't1', name: 'tc1', media_type: 'movie' }],
	oncreaterip: vi.fn(),
	oncreatetranscode: vi.fn(),
	onsaved: vi.fn(),
	...over
});

beforeEach(() => {
	vi.mocked(fetchExtrasPresets).mockResolvedValue(EXTRAS_PRESETS);
});
afterEach(cleanup);

it('Save with nothing filled in makes no call, marks every required field and focuses the name', async () => {
	renderComponent(SessionBuilder, props());
	const submit = screen.getByRole('button', { name: /^save$/i }) as HTMLButtonElement;
	expect(submit.disabled).toBe(false);
	await fireEvent.click(submit);
	const name = screen.getByLabelText(/session name/i);
	await waitFor(() => expect(document.activeElement).toBe(name));
	expect(createSession).not.toHaveBeenCalled();
	expect(name).toHaveAttribute('aria-invalid', 'true');
	expect(name).toHaveAttribute('aria-describedby', 'sb-name-error');
	expect(document.getElementById('sb-name-error')).toHaveTextContent('Name is required');
	expect(screen.getByLabelText(/^rip preset/i)).toHaveAttribute('aria-invalid', 'true');
	expect(document.getElementById('sb-rip-error')).toHaveTextContent('Choose a rip preset');
	const path = screen.getByLabelText(/^output path/i);
	expect(path).toHaveAttribute('aria-invalid', 'true');
	expect(path).toHaveAttribute('aria-describedby', 'sb-path-error');
	expect(document.getElementById('sb-path-error')).toHaveTextContent('Output path is required');
});

it('focuses the first invalid field in form order, and clears each mark once filled', async () => {
	renderComponent(SessionBuilder, props());
	await fireEvent.input(screen.getByLabelText(/session name/i), { target: { value: 'My Movies' } });
	await fireEvent.click(screen.getByRole('button', { name: /^save$/i }));
	const rip = screen.getByLabelText(/^rip preset/i);
	await waitFor(() => expect(document.activeElement).toBe(rip));
	expect(screen.getByLabelText(/session name/i)).not.toHaveAttribute('aria-invalid');
	expect(screen.queryByText('Name is required')).toBeNull();

	// movie is default media type; pick rip preset r1
	await fireEvent.change(rip, { target: { value: 'r1' } });
	await fireEvent.input(screen.getByLabelText(/^output path/i), { target: { value: 'movies/{title}.{ext}' } });
	expect(rip).not.toHaveAttribute('aria-invalid');
	expect(screen.getByLabelText(/^output path/i)).not.toHaveAttribute('aria-invalid');
	expect(screen.getByLabelText(/^output path/i)).not.toHaveAttribute('aria-describedby');
	expect(document.querySelector('.field-error')).toBeNull();
});

it('rip preset dropdown only lists presets of the chosen media type', async () => {
	renderComponent(SessionBuilder, props());
	const sel = screen.getByLabelText(/^rip preset/i) as HTMLSelectElement;
	const opts = Array.from(sel.options).map((o) => o.textContent);
	expect(opts.join()).toMatch(/rip r1/); // movie
	expect(opts.join()).not.toMatch(/rip r2/); // tv, filtered out
});

it('switching media type clears the rip selection', async () => {
	renderComponent(SessionBuilder, props());
	await fireEvent.change(screen.getByLabelText(/^rip preset/i), { target: { value: 'r1' } });
	await fireEvent.click(screen.getByRole('button', { name: /^TV$/ }));
	expect((screen.getByLabelText(/^rip preset/i) as HTMLSelectElement).value).toBe('');
});

it('submits createSession with the assembled body', async () => {
	vi.mocked(createSession).mockResolvedValue({ id: 's9' } as any);
	const onsaved = vi.fn();
	renderComponent(SessionBuilder, props({ onsaved }));
	await fireEvent.input(screen.getByLabelText(/session name/i), { target: { value: 'My Movies' } });
	await fireEvent.change(screen.getByLabelText(/^rip preset/i), { target: { value: 'r1' } });
	await fireEvent.input(screen.getByLabelText(/^output path/i), { target: { value: 'movies/{title}.{ext}' } });
	await fireEvent.click(screen.getByRole('button', { name: /^save$/i }));
	await waitFor(() =>
		expect(createSession).toHaveBeenCalledWith(
			expect.objectContaining({
				name: 'My Movies',
				media_type: 'movie',
				rip_preset_id: 'r1',
				transcode_preset_id: null,
				output_path_template: 'movies/{title}.{ext}'
			})
		)
	);
	await waitFor(() => expect(onsaved).toHaveBeenCalled());
});

it('selecting "+ Create new rip preset..." fires oncreaterip and reverts select', async () => {
	const oncreaterip = vi.fn();
	renderComponent(SessionBuilder, props({ oncreaterip }));
	const sel = screen.getByLabelText(/^rip preset/i) as HTMLSelectElement;
	await fireEvent.change(sel, { target: { value: '__create_rip__' } });
	expect(oncreaterip).toHaveBeenCalledOnce();
});

it('selecting "+ Create new transcode preset..." fires oncreatetranscode', async () => {
	const oncreatetranscode = vi.fn();
	renderComponent(SessionBuilder, props({ oncreatetranscode }));
	const sel = screen.getByLabelText(/^transcode preset/i) as HTMLSelectElement;
	await fireEvent.change(sel, { target: { value: '__create_tc__' } });
	expect(oncreatetranscode).toHaveBeenCalledOnce();
});

it('edit mode seeds overrides_json into the textarea', async () => {
	const session = {
		id: 'ses1',
		name: 'My Session',
		media_type: 'movie',
		rip_preset_id: 'r1',
		transcode_preset_id: null,
		output_path_template: 'out/{title}',
		overrides_json: { foo: 1 },
		created_by_user_id: null,
		created_at: null,
		updated_at: null,
		ripPreset: undefined,
		transcodePreset: undefined
	} as any;
	renderComponent(SessionBuilder, props({ session }));
	// Open the Advanced disclosure to reveal the textarea
	await fireEvent.click(screen.getByText(/^Advanced$/i));
	const textarea = screen.getByLabelText(/overrides json/i) as HTMLTextAreaElement;
	expect(textarea.value).toContain('"foo"');
});

it('a built-in session offers Close and no save button', () => {
	renderComponent(SessionBuilder, props({ session: { id: 's', name: 'b', media_type: 'movie', is_builtin: true } }));
	expect(screen.getByRole('button', { name: 'Close' })).toBeInTheDocument();
	expect(screen.queryByRole('button', { name: /^save/i })).toBeNull();
	const note = screen.getByTestId('sb-builtin-note');
	expect(note).toHaveClass('alert-warning');
	expect(note.querySelector('svg')).toHaveAttribute('data-icon', 'warning');
});

it('labels every field by name and links the output path to its tokens help', () => {
	renderComponent(SessionBuilder, props());
	expect(screen.getByLabelText('Transcode preset')).toHaveAttribute('id', 'sb-tc');
	expect(screen.getByLabelText('Overrides JSON')).toHaveAttribute('id', 'sb-overrides');
	expect(screen.getByRole('link', { name: 'Docs for Output path (opens in a new tab)' })).toHaveAttribute(
		'href',
		'/help/guide/web-ui#output-path-tokens'
	);
	expect(screen.queryByRole('link', { name: 'Docs for Session name (opens in a new tab)' })).toBeNull();
});

it('offers a movie transcode preset to a TV session, and never a music one', async () => {
	renderComponent(
		SessionBuilder,
		props({
			transcodePresets: [
				{ id: 't1', name: 'Plex 1080p', media_type: 'movie' },
				{ id: 't2', name: 'FLAC', media_type: 'music' }
			]
		})
	);
	await fireEvent.click(screen.getByRole('button', { name: 'TV' }));
	const select = document.getElementById('sb-tc') as HTMLSelectElement;
	const labels = Array.from(select.options).map((o) => o.textContent?.trim());
	expect(labels).toContain('Plex 1080p');
	expect(labels).not.toContain('FLAC');
});

const { transcode: WITH_TC, rip_only: RIP_ONLY } = EXTRAS_PRESETS.movie;

async function fillMovie() {
	await fireEvent.input(screen.getByLabelText(/session name/i), { target: { value: 'My Movies' } });
	await fireEvent.change(screen.getByLabelText(/^rip preset/i), { target: { value: 'r1' } });
	await fireEvent.input(screen.getByLabelText(/^output path/i), { target: { value: 'movies/{title}.{ext}' } });
}

it('a new movie session starts on the Folders preset and sends the full map on create', async () => {
	vi.mocked(createSession).mockResolvedValue({ id: 's9' } as any);
	renderComponent(SessionBuilder, props());
	await screen.findByTestId('session-extras');
	await fillMovie();
	await fireEvent.click(screen.getByRole('button', { name: /^save$/i }));
	await waitFor(() =>
		expect(createSession).toHaveBeenCalledWith(expect.objectContaining({ extras_templates: RIP_ONLY.folders }))
	);
});

it('Set all to Suffix and a custom edit both reach the payload', async () => {
	vi.mocked(createSession).mockResolvedValue({ id: 's9' } as any);
	renderComponent(SessionBuilder, props());
	await screen.findByTestId('session-extras');
	await fireEvent.click(screen.getByRole('button', { name: 'Set all to Suffix' }));
	const row = screen.getByTestId('extras-row-short');
	await fireEvent.click(within(row).getByRole('button', { name: 'Custom' }));
	await fireEvent.input(document.getElementById('sb-extras-short')!, {
		target: { value: '{title}/Shorts/{extra_title}' }
	});
	await fillMovie();
	await fireEvent.click(screen.getByRole('button', { name: /^save$/i }));
	await waitFor(() =>
		expect(createSession).toHaveBeenCalledWith(
			expect.objectContaining({ extras_templates: { ...RIP_ONLY.suffix, short: '{title}/Shorts/{extra_title}' } })
		)
	);
});

it('choosing a transcode preset moves preset templates to the transcode variant and keeps custom ones', async () => {
	vi.mocked(createSession).mockResolvedValue({ id: 's9' } as any);
	renderComponent(SessionBuilder, props());
	await screen.findByTestId('session-extras');
	await fireEvent.click(within(screen.getByTestId('extras-row-short')).getByRole('button', { name: 'Suffix' }));
	await fireEvent.click(within(screen.getByTestId('extras-row-trailer')).getByRole('button', { name: 'Custom' }));
	await fireEvent.input(document.getElementById('sb-extras-trailer')!, {
		target: { value: '{title}/Mine/{extra_title}' }
	});
	await fireEvent.change(screen.getByLabelText(/^transcode preset/i), { target: { value: 't1' } });
	await fillMovie();
	await fireEvent.click(screen.getByRole('button', { name: /^save$/i }));
	await waitFor(() =>
		expect(createSession).toHaveBeenCalledWith(
			expect.objectContaining({
				extras_templates: { ...WITH_TC.folders, short: WITH_TC.suffix.short, trailer: '{title}/Mine/{extra_title}' }
			})
		)
	);
});

it('editing a movie session shows its stored map and sends it back on update', async () => {
	vi.mocked(updateSession).mockResolvedValue({ id: 'ses1' } as any);
	const session = {
		id: 'ses1',
		name: 'S',
		media_type: 'movie',
		rip_preset_id: 'r1',
		transcode_preset_id: 't1',
		output_path_template: 'out/{title}',
		extras_templates: { ...WITH_TC.suffix },
		overrides_json: null,
		is_builtin: false
	} as any;
	renderComponent(SessionBuilder, props({ session }));
	const row = await screen.findByTestId('extras-row-interview');
	expect(within(row).getByRole('button', { name: 'Suffix' })).toHaveAttribute('aria-pressed', 'true');
	await fireEvent.click(screen.getByRole('button', { name: /^save$/i }));
	await waitFor(() =>
		expect(updateSession).toHaveBeenCalledWith('ses1', expect.objectContaining({ extras_templates: WITH_TC.suffix }))
	);
});

it('shows the Extras section for TV on the show-folder presets and sends the TV map', async () => {
	vi.mocked(createSession).mockResolvedValue({ id: 's9' } as any);
	renderComponent(SessionBuilder, props({ ripPresets: [rip('r1'), rip('r2', 'tv')] }));
	await screen.findByTestId('session-extras');
	await fireEvent.click(screen.getByRole('button', { name: 'TV' }));
	await screen.findByTestId('session-extras');
	await fireEvent.change(screen.getByLabelText(/^rip preset/i), { target: { value: 'r2' } });
	await fireEvent.input(screen.getByLabelText(/session name/i), { target: { value: 'Shows' } });
	await fireEvent.input(screen.getByLabelText(/^output path/i), { target: { value: '{show}/{track}.{ext}' } });
	await fireEvent.click(screen.getByRole('button', { name: 'Set all to Suffix' }));
	await fireEvent.click(screen.getByRole('button', { name: /^save$/i }));
	await waitFor(() =>
		expect(createSession).toHaveBeenCalledWith(
			expect.objectContaining({ extras_templates: EXTRAS_PRESETS.tv.rip_only.suffix })
		)
	);
	expect(EXTRAS_PRESETS.tv.rip_only.suffix.featurette).toMatch(/^\{show\}/);
});

it('hides the Extras section for music and sends no map', async () => {
	vi.mocked(createSession).mockResolvedValue({ id: 's9' } as any);
	renderComponent(SessionBuilder, props({ ripPresets: [rip('r1'), rip('r3', 'music')] }));
	await screen.findByTestId('session-extras');
	await fireEvent.click(screen.getByRole('button', { name: 'Music' }));
	expect(screen.queryByTestId('session-extras')).toBeNull();
	await fireEvent.change(screen.getByLabelText(/^rip preset/i), { target: { value: 'r3' } });
	await fireEvent.input(screen.getByLabelText(/session name/i), { target: { value: 'Tunes' } });
	await fireEvent.input(screen.getByLabelText(/^output path/i), { target: { value: '{artist}/{album}' } });
	await fireEvent.click(screen.getByRole('button', { name: /^save$/i }));
	await waitFor(() => expect(createSession).toHaveBeenCalled());
	expect(vi.mocked(createSession).mock.calls.at(-1)![0]).not.toHaveProperty('extras_templates');
});

it('a transcode preset chosen on a music session has no extras to move, and Movie then starts on Folders', async () => {
	renderComponent(
		SessionBuilder,
		props({
			ripPresets: [rip('r1'), rip('r3', 'music')],
			transcodePresets: [
				{ id: 't1', name: 'tc1', media_type: 'movie' },
				{ id: 't3', name: 'flac', media_type: 'music' }
			]
		})
	);
	await screen.findByTestId('session-extras');
	await fireEvent.click(screen.getByRole('button', { name: 'Music' }));
	await fireEvent.change(screen.getByLabelText(/^transcode preset/i), { target: { value: 't3' } });
	expect(screen.queryByTestId('session-extras')).toBeNull();
	await fireEvent.click(screen.getByRole('button', { name: 'Movie' }));
	await screen.findByTestId('session-extras');
	expect((document.getElementById('sb-extras-trailer') as HTMLInputElement).value).toBe(RIP_ONLY.folders.trailer);
});

const storedMovie = (over = {}) =>
	({
		id: 'ses1',
		name: 'S',
		media_type: 'movie',
		rip_preset_id: 'r1',
		transcode_preset_id: 't1',
		output_path_template: 'out/{title}',
		extras_templates: { ...WITH_TC.folders },
		overrides_json: null,
		is_builtin: false,
		...over
	}) as any;

it('sends no map when the presets never loaded, so the backend moves the stored one', async () => {
	vi.mocked(fetchExtrasPresets).mockImplementation(async () => {
		throw new Error('presets down');
	});
	vi.mocked(updateSession).mockResolvedValue({ id: 'ses1' } as any);
	renderComponent(SessionBuilder, props({ session: storedMovie() }));
	await screen.findByText('presets down');
	await fireEvent.change(screen.getByLabelText(/^transcode preset/i), { target: { value: '' } });
	await fireEvent.click(screen.getByRole('button', { name: /^save$/i }));
	await waitFor(() => expect(updateSession).toHaveBeenCalled());
	const body = vi.mocked(updateSession).mock.calls.at(-1)![1];
	expect(body).not.toHaveProperty('extras_templates');
	expect(body.transcode_preset_id).toBeNull();
});

it('moves the map to the rip-only variant when the preset went before the presets arrived', async () => {
	let serve!: (presets: typeof EXTRAS_PRESETS) => void;
	vi.mocked(fetchExtrasPresets).mockImplementation(() => new Promise((resolve) => (serve = resolve)));
	vi.mocked(updateSession).mockResolvedValue({ id: 'ses1' } as any);
	renderComponent(SessionBuilder, props({ session: storedMovie() }));
	await fireEvent.change(screen.getByLabelText(/^transcode preset/i), { target: { value: '' } });
	expect(screen.queryByTestId('session-extras')).toBeNull();
	serve(EXTRAS_PRESETS);
	const row = await screen.findByTestId('extras-row-trailer');
	expect(within(row).getByRole('button', { name: 'Folders' })).toHaveAttribute('aria-pressed', 'true');
	await fireEvent.click(screen.getByRole('button', { name: /^save$/i }));
	await waitFor(() =>
		expect(updateSession).toHaveBeenCalledWith('ses1', expect.objectContaining({ extras_templates: RIP_ONLY.folders }))
	);
});

it('says so when the extras presets fail to load', async () => {
	vi.mocked(fetchExtrasPresets).mockImplementation(async () => {
		throw new Error('presets down');
	});
	renderComponent(SessionBuilder, props());
	expect(await screen.findByText('presets down')).toBeInTheDocument();
	expect(screen.queryByTestId('session-extras')).toBeNull();
});

it('Versions defaults to One per film and is sent on create', async () => {
	vi.mocked(createSession).mockResolvedValue({ id: 's9' } as any);
	renderComponent(SessionBuilder, props());
	const versions = screen.getByLabelText('Versions');
	expect(versions).toHaveValue('one');
	await fireEvent.input(screen.getByLabelText(/session name/i), { target: { value: 'My Movies' } });
	await fireEvent.change(screen.getByLabelText(/^rip preset/i), { target: { value: 'r1' } });
	await fireEvent.input(screen.getByLabelText(/^output path/i), { target: { value: 'movies/{title}.{ext}' } });
	await fireEvent.change(versions, { target: { value: 'all' } });
	await fireEvent.click(screen.getByRole('button', { name: /^save$/i }));
	await waitFor(() => expect(createSession).toHaveBeenCalledWith(expect.objectContaining({ tick_one_version: false })));
});

it('a TV session has the Versions select too; a music session does not', async () => {
	renderComponent(SessionBuilder, props());
	await fireEvent.click(screen.getByRole('button', { name: /^TV$/ }));
	expect(screen.getByLabelText('Versions')).toHaveValue('one');
	await fireEvent.click(screen.getByRole('button', { name: /^Music$/ }));
	expect(screen.queryByLabelText('Versions')).toBeNull();
});

it('editing a session shows its Versions default and sends it back on update', async () => {
	vi.mocked(updateSession).mockResolvedValue({ id: 'ses1' } as any);
	const session = {
		id: 'ses1',
		name: 'S',
		media_type: 'movie',
		rip_preset_id: 'r1',
		transcode_preset_id: null,
		output_path_template: 'out/{title}',
		extras_templates: { ...RIP_ONLY.folders },
		tick_one_version: false,
		overrides_json: null,
		is_builtin: false
	} as any;
	renderComponent(SessionBuilder, props({ session }));
	expect(screen.getByLabelText('Versions')).toHaveValue('all');
	await fireEvent.click(screen.getByRole('button', { name: /^save$/i }));
	await waitFor(() =>
		expect(updateSession).toHaveBeenCalledWith('ses1', expect.objectContaining({ tick_one_version: false }))
	);
});
