import { it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, within, cleanup } from '$lib/testing/render';
vi.mock('$lib/api/sessions', () => ({
	previewTemplate: vi.fn().mockResolvedValue({ expansion: 'p', expansion_without_optional: null })
}));
import { previewTemplate } from '$lib/api/sessions';
import ExtrasEditor from '../ExtrasEditor.svelte';
import { EXTRAS_PRESETS } from '../../../sessions/__tests__/extras-fixture';

const presets = EXTRAS_PRESETS.movie.transcode;
const props = (over = {}) => ({
	templates: { ...presets.folders },
	mediaType: 'movie',
	presets,
	hasTranscodePreset: true,
	onchange: vi.fn(),
	...over
});

afterEach(cleanup);

it('lists a row per extra kind with the shared role labels, all on Folders', () => {
	renderComponent(ExtrasEditor, props());
	for (const label of ['Trailer', 'Featurette', 'Deleted scene', 'Behind the scenes', 'Interview', 'Short', 'Extra']) {
		expect(screen.getByRole('group', { name: `${label} template` })).toBeInTheDocument();
	}
	const row = screen.getByTestId('extras-row-trailer');
	expect(within(row).getByRole('button', { name: 'Folders' })).toHaveAttribute('aria-pressed', 'true');
	expect(within(row).getByRole('button', { name: 'Suffix' })).toHaveAttribute('aria-pressed', 'false');
});

it("Suffix on a row writes that role's suffix preset", async () => {
	const onchange = vi.fn();
	renderComponent(ExtrasEditor, props({ onchange }));
	await fireEvent.click(within(screen.getByTestId('extras-row-featurette')).getByRole('button', { name: 'Suffix' }));
	expect(onchange).toHaveBeenCalledWith({ ...presets.folders, featurette: presets.suffix.featurette });
	expect(presets.suffix.featurette).toBe('{title} ({year?})/{extra_title} - {transcode_slug}-featurette.{ext}');
});

it("Set all to Suffix writes every role's suffix preset, and Folders puts them back", async () => {
	const onchange = vi.fn();
	renderComponent(ExtrasEditor, props({ onchange }));
	await fireEvent.click(screen.getByRole('button', { name: 'Set all to Suffix' }));
	expect(onchange).toHaveBeenLastCalledWith(presets.suffix);
	await fireEvent.click(screen.getByRole('button', { name: 'Set all to Folders' }));
	expect(onchange).toHaveBeenLastCalledWith(presets.folders);
});

it('Set all takes a Custom row back to the preset too', async () => {
	renderComponent(ExtrasEditor, props());
	const row = screen.getByTestId('extras-row-short');
	await fireEvent.click(within(row).getByRole('button', { name: 'Custom' }));
	expect(within(row).getByRole('button', { name: 'Custom' })).toHaveAttribute('aria-pressed', 'true');
	await fireEvent.click(screen.getByRole('button', { name: 'Set all to Folders' }));
	expect(within(row).getByRole('button', { name: 'Folders' })).toHaveAttribute('aria-pressed', 'true');
	expect(document.getElementById('sb-extras-short')).toBeDisabled();
});

it('labels a role the presets list but the UI has no label for by its value', () => {
	const withBloopers = {
		folders: { ...presets.folders, bloopers: '{title}/Bloopers/{extra_title}.{ext}' },
		suffix: { ...presets.suffix, bloopers: '{title}/{extra_title}-bloopers.{ext}' }
	};
	renderComponent(ExtrasEditor, props({ presets: withBloopers, templates: { ...withBloopers.folders } }));
	expect(screen.getByRole('group', { name: 'bloopers template' })).toBeInTheDocument();
});

it('tells a TV session its suffix files sit in the show folder, and a movie the one-file condition', () => {
	const tv = EXTRAS_PRESETS.tv.transcode;
	renderComponent(ExtrasEditor, props({ mediaType: 'tv', presets: tv, templates: { ...tv.folders } }));
	expect(screen.getByText(/in the show folder/)).toBeInTheDocument();
	expect(screen.queryByText(/holds one/)).toBeNull();
	cleanup();
	renderComponent(ExtrasEditor, props());
	expect(screen.getByText(/holds one movie file/)).toBeInTheDocument();
	expect(screen.queryByText(/show folder/)).toBeNull();
});

it('says that a rip-only session moves the ripped title as it is', () => {
	renderComponent(ExtrasEditor, props({ hasTranscodePreset: false, presets: EXTRAS_PRESETS.movie.rip_only }));
	expect(screen.getByText(/the ripped title is moved as it is/)).toBeInTheDocument();
	cleanup();
	renderComponent(ExtrasEditor, props());
	expect(screen.queryByText(/the ripped title is moved as it is/)).toBeNull();
});

it("Custom unlocks the row's template input and edits go out in the map", async () => {
	const onchange = vi.fn();
	renderComponent(ExtrasEditor, props({ onchange }));
	const input = document.getElementById('sb-extras-short') as HTMLInputElement;
	expect(input).toBeDisabled();
	await fireEvent.click(within(screen.getByTestId('extras-row-short')).getByRole('button', { name: 'Custom' }));
	expect(input).not.toBeDisabled();
	await fireEvent.input(input, { target: { value: '{title}/Shorts/{extra_title}.{ext}' } });
	expect(onchange).toHaveBeenCalledWith({ ...presets.folders, short: '{title}/Shorts/{extra_title}.{ext}' });
});

it('shows a template that matches no preset as Custom and previews it in the extra scope', async () => {
	renderComponent(ExtrasEditor, props({ templates: { ...presets.folders, trailer: '{title}/mine' } }));
	const row = screen.getByTestId('extras-row-trailer');
	expect(within(row).getByRole('button', { name: 'Custom' })).toHaveAttribute('aria-pressed', 'true');
	await vi.waitFor(() =>
		expect(previewTemplate).toHaveBeenCalledWith(
			expect.objectContaining({ template: '{title}/mine', media_type: 'movie', scope: 'extra' })
		)
	);
});

it('takes a Custom row back to a preset', async () => {
	const onchange = vi.fn();
	renderComponent(ExtrasEditor, props({ onchange }));
	const row = screen.getByTestId('extras-row-short');
	await fireEvent.click(within(row).getByRole('button', { name: 'Custom' }));
	await fireEvent.click(within(row).getByRole('button', { name: 'Suffix' }));
	expect(onchange).toHaveBeenLastCalledWith({ ...presets.folders, short: presets.suffix.short });
	expect(document.getElementById('sb-extras-short')).toBeDisabled();
});

it('offers the extra title as a token chip on a Custom row and inserts it', async () => {
	const onchange = vi.fn();
	renderComponent(ExtrasEditor, props({ onchange }));
	const row = screen.getByTestId('extras-row-short');
	await fireEvent.click(within(row).getByRole('button', { name: 'Custom' }));
	await fireEvent.click(within(row).getByRole('button', { name: '{extra_title}' }));
	expect(onchange).toHaveBeenLastCalledWith({ ...presets.folders, short: `${presets.folders.short}{extra_title}` });
});

it("previews a show's extras against the TV tokens", async () => {
	const tv = EXTRAS_PRESETS.tv.transcode;
	renderComponent(
		ExtrasEditor,
		props({ mediaType: 'tv', presets: tv, templates: { ...tv.folders, trailer: '{show}/mine' } })
	);
	await vi.waitFor(() =>
		expect(previewTemplate).toHaveBeenCalledWith(
			expect.objectContaining({ template: '{show}/mine', media_type: 'tv', scope: 'extra' })
		)
	);
	expect(screen.getByText(/in the show's folder/)).toBeInTheDocument();
	const row = screen.getByTestId('extras-row-trailer');
	expect(within(row).getByRole('button', { name: '{show}' })).toBeInTheDocument();
	expect(within(row).getByRole('button', { name: '{extra_title}' })).toBeInTheDocument();
});
