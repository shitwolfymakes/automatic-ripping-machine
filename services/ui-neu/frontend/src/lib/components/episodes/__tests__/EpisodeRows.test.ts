// The Include box on the Match Episodes rows: its title and state follow the rip plan.
// The branches left uncovered in EpisodeRows.svelte are the `?? ''` arms Svelte compiles around each template
// interpolation; they cannot run, since every interpolated value here is a string.
import { describe, it, expect, afterEach, vi } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent, within } from '$lib/testing/render';
import EpisodeRows from '../EpisodeRows.svelte';
import type { EpisodeRow } from '../../../episodes/episode-model';
import type { TrackStatus } from '$lib/types/api.gen';
import { createJob, plan } from '../../../__fixtures__/job';

afterEach(cleanup);

const row = (status: TrackStatus, o: Partial<EpisodeRow> = {}): EpisodeRow => ({
	trackId: 'trk_0',
	ref: 't00',
	length: '10:00',
	code: 'S01E01',
	name: 'Pilot',
	origin: { kind: 'none', source: null },
	confidence: null,
	proposed: null,
	changed: false,
	handSet: false,
	holdReason: null,
	nameSet: false,
	customName: null,
	skip: false,
	duplicateOf: null,
	season: 1,
	episode: 1,
	seconds: 600,
	excluded: status === 'skipped' || status === 'cancelled',
	status,
	unrippable: false,
	attempts: 0,
	pickValue: '',
	...o
});

function box(status: TrackStatus, job: Parameters<typeof createJob>[0]): HTMLElement {
	renderComponent(EpisodeRows, {
		job: createJob(job),
		rows: [row(status)],
		onexclude: () => {}
	});
	return screen.getAllByRole('checkbox', { name: 'Include t00' })[0];
}

describe('EpisodeRows include all', () => {
	const disc = [
		row('queued', { trackId: 'a', ref: 't00', excluded: true }),
		row('queued', { trackId: 'b', ref: 't01' }),
		row('skipped', { trackId: 'c', ref: 't02' })
	];
	const all = () => screen.getByRole('checkbox', { name: 'Include every track' });

	it.each([
		['the table header', false],
		['above the cards on a phone', true]
	])('ticks every track that can be included, from %s', async (_name, phone) => {
		const onexcludeall = vi.fn(() => Promise.resolve(true));
		renderComponent(EpisodeRows, { job: createJob(), rows: disc, phone, onexclude: () => {}, onexcludeall });
		await fireEvent.click(all());
		expect(onexcludeall).toHaveBeenCalledWith([{ track_id: 'a', excluded: false }]);
	});

	it.each([false, true])('is absent for a reader (phone: %s)', (phone) => {
		renderComponent(EpisodeRows, { job: createJob(), rows: disc, phone });
		expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
	});
});

describe('EpisodeRows include box', () => {
	it('rips and transcodes in per-title mode before the rip', () => {
		const b = box('queued', { status: 'awaiting_review', rip_plan: plan('per_title') });
		expect(b).toHaveAttribute('title', 'Rip and transcode this title');
		expect(b).toBeEnabled();
	});

	it('only includes the title in the transcode in mkv all mode', () => {
		expect(box('queued', { status: 'awaiting_review', rip_plan: plan('mkv_all') })).toHaveAttribute(
			'title',
			'Include this title in the transcode'
		);
	});

	it.each(['skipped', 'cancelled'] as const)('is disabled for a %s title, which was not ripped', (status) => {
		const b = box(status, { status: 'ripped', rip_invocation: 'per_title' });
		expect(b).toBeDisabled();
		expect(b).toHaveAttribute('title', 'Not ripped: unticked before a per-title rip reached it, or cancelled');
	});

	it('says an untick skips the rip of a title a per-title rip has not reached', () => {
		const b = box('queued', { status: 'ripping', rip_method: 'per_title', rip_invocation: 'per_title' });
		expect(b).toBeEnabled();
		expect(b).toHaveAttribute(
			'title',
			'Rip and transcode this title. Unticked now, it is not ripped and cannot be ticked again'
		);
	});

	it('is open for a failed title, which the server lets you untick', () => {
		expect(box('failed', { status: 'ripped', rip_invocation: 'per_title' })).toBeEnabled();
	});
});

const TMDB = 'placement:episode_runtime:tmdb';
const OUTPUT = {
	session: 'TV',
	folder: 'TV/Show/Season 01/',
	names: new Map([
		['trk_0', { prefix: '', stem: 'Show - s01e01 - Pilot', path: 'TV/Show/Season 01/Show - s01e01 - Pilot.mkv' }],
		['trk_1', { prefix: 'Extras/', stem: 'Deleted scenes', path: 'TV/Show/Season 01/Extras/Deleted scenes.mkv' }]
	])
};
const auto = { kind: 'auto', source: TMDB } as const;

function rows(list: EpisodeRow[], props: Record<string, unknown> = {}) {
	const handlers = { onpick: vi.fn(), onrename: vi.fn(), onrevert: vi.fn(), onseason: vi.fn() };
	renderComponent(EpisodeRows, {
		job: createJob(),
		rows: list,
		output: OUTPUT,
		headerSource: TMDB,
		headerLabel: 'TMDb',
		optionsFor: () => [{ value: 's1e2', label: 'E02 Second' }],
		seasons: [1],
		...handlers,
		...props
	});
	return handlers;
}

describe('EpisodeRows columns', () => {
	it('reads Include, Placement, Match, Output name, Track, Length, then actions', () => {
		rows([row('queued', { origin: auto })]);
		const heads = screen.getAllByRole('columnheader').map((h) => h.textContent?.trim());
		expect(heads).toEqual(['Include', 'Placement', 'Match', 'Output name', 'Track', 'Length', 'Actions']);
	});
	it('puts the guess, the skip suggestion and a repeated episode in the Match column', () => {
		rows([
			row('queued', {
				origin: { kind: 'guess', source: TMDB },
				confidence: 0.5,
				skip: true,
				duplicateOf: 't04'
			})
		]);
		const cells = within(screen.getAllByRole('row')[1]).getAllByRole('cell');
		const match = cells[2];
		expect(within(match).getByText('guess 0.50')).toBeInTheDocument();
		expect(within(match).getByText('skip?')).toBeInTheDocument();
		expect(within(match).getByText('same episode as t04')).toBeInTheDocument();
		expect(within(cells[0]).queryByText('skip?')).toBeNull();
		expect(within(cells[1]).queryByText('guess 0.50')).toBeNull();
	});
	it('shows each track its output name inside the shared folder', () => {
		rows([
			row('queued', { origin: auto }),
			row('queued', { trackId: 'trk_1', ref: 't01', code: 'Extra', origin: auto })
		]);
		expect(screen.getByRole('button', { name: 'Edit Output name for t00' })).toHaveTextContent('Show - s01e01 - Pilot');
		expect(screen.getByText('Extras/')).toBeInTheDocument();
		expect(screen.getByRole('button', { name: 'Edit Output name for t01' })).toHaveTextContent('Deleted scenes');
	});
	it('says an unticked track is not transcoded before Start', () => {
		const job = createJob({ status: 'awaiting_review', rip_plan: plan('per_title') });
		rows([row('queued', { origin: auto, excluded: true })], { job });
		const cells = within(screen.getAllByRole('row')[1]).getAllByRole('cell');
		expect(within(cells[3]).getByText('Not transcoded')).toBeInTheDocument();
		expect(within(cells[2]).getByText('skipped at Start')).toBeInTheDocument();
	});
});

describe('EpisodeRows marks', () => {
	it("marks nothing on the header source's own values", () => {
		rows([row('queued', { origin: auto, confidence: 0.98 })]);
		expect(screen.queryByText(/^guess|^you$/)).toBeNull();
		expect(screen.queryByText('0.98')).toBeNull();
	});
	it('marks a hand-set placement and name "you", with Revert', () => {
		rows([row('queued', { origin: { kind: 'you', source: null }, handSet: true, nameSet: true })]);
		expect(screen.getAllByText('you')).toHaveLength(2);
		expect(screen.getByRole('button', { name: 'Revert' })).toBeInTheDocument();
	});
	it('marks an unsure match with its confidence and the hold reason on hover', () => {
		rows([row('queued', { origin: { kind: 'guess', source: TMDB }, confidence: 0.5, holdReason: 'Loose fit.' })]);
		expect(screen.getByText('guess 0.50')).toHaveAttribute('title', 'Loose fit.');
	});
	it('marks a track the source suggests skipping', () => {
		rows([row('queued', { origin: auto, skip: true })]);
		expect(screen.getByText('skip?')).toHaveAttribute('title', 'TMDb suggests skipping this track');
	});
	it('says "The source" suggests the skip when the header names none', () => {
		rows([row('queued', { origin: auto, skip: true })], { headerLabel: null });
		expect(screen.getByText('skip?')).toHaveAttribute('title', 'The source suggests skipping this track');
	});
	it('offers only "Not placed" and the current value on a row with no choices', () => {
		rows([row('queued', { origin: auto, pickValue: 's1e1' })], { optionsFor: () => null });
		const options = within(screen.getByLabelText('Set placement for t00')).getAllByRole('option');
		expect(options.map((o) => o.textContent)).toEqual(['Not placed', 'S01E01 Pilot']);
	});
	it('names the other row holding the same episode', () => {
		rows([row('queued', { origin: auto, duplicateOf: 't04' })]);
		expect(screen.getByText('same episode as t04')).toBeInTheDocument();
	});
	it("shows a failed save in the row's actions slot", () => {
		rows([row('queued', { origin: auto })], { rowErrors: { trk_0: 'HTTP 500' } });
		expect(screen.getByRole('alert')).toHaveTextContent('Not saved: HTTP 500');
	});
});

describe('EpisodeRows rip states', () => {
	const ripped = (rip_invocation: 'mkv_all' | 'per_title') =>
		createJob({ status: 'ripped', rip_invocation, metadata_json: { rip_min_length_seconds: 120 } });
	const cellsOf = () => within(screen.getAllByRole('row')[1]).getAllByRole('cell');

	it('shows the live percent of the title being ripped in the Match column', () => {
		rows([row('in_progress', { origin: auto })], { job: createJob({ status: 'ripping' }), ripPct: () => 42 });
		expect(within(cellsOf()[2]).getByText('ripping 42%')).toBeInTheDocument();
		expect(screen.getByRole('button', { name: 'Edit Output name for t00' })).toBeInTheDocument();
	});

	it('says a skipped title has no file, and keeps its placement editable', () => {
		rows([row('skipped', { origin: auto })], { job: ripped('per_title'), onexclude: () => {} });
		const cells = cellsOf();
		expect(within(cells[2]).getByText('not ripped')).toBeInTheDocument();
		expect(within(cells[3]).getByText('No file')).toBeInTheDocument();
		expect(screen.getByLabelText('Set placement for t00')).toBeInTheDocument();
	});

	it('keeps an unticked title of a full-disc rip includable and named', () => {
		rows([row('done', { origin: auto, excluded: true })], { job: ripped('mkv_all'), onexclude: () => {} });
		expect(screen.getByRole('checkbox', { name: 'Include t00' })).toBeEnabled();
		expect(within(cellsOf()[2]).getByText('ripped, not transcoded')).toBeInTheDocument();
		expect(screen.getByRole('button', { name: 'Edit Output name for t00' })).toBeInTheDocument();
	});

	it('names the minimum a too-short title fell under', () => {
		rows([row('failed', { origin: auto, excluded: true, seconds: 45 })], { job: ripped('mkv_all') });
		expect(within(cellsOf()[2]).getByText('not ripped: under 2:00')).toBeInTheDocument();
		expect(within(cellsOf()[3]).getByText('No file')).toBeInTheDocument();
	});

	it('marks a failed rip as a fault and keeps the name editable', () => {
		rows([row('failed', { origin: auto })], { job: ripped('per_title') });
		expect(within(cellsOf()[2]).getByText('rip failed')).toHaveClass('chip-danger');
		expect(screen.getByRole('button', { name: 'Edit Output name for t00' })).toBeInTheDocument();
	});
});

describe('EpisodeRows editing in place', () => {
	it('shows the season and episode selects in place of the placement text, and saves on pick', async () => {
		const h = rows([row('queued', { origin: auto, pickValue: 's1e1' })]);
		expect(screen.queryByRole('button', { name: /^Edit placement for/ })).toBeNull();
		expect(screen.getByLabelText('Season for t00')).toBeInTheDocument();
		await fireEvent.change(screen.getByLabelText('Set placement for t00'), { target: { value: 's1e2' } });
		expect(h.onpick).toHaveBeenCalledWith('trk_0', 's1e2');
		expect(screen.getByLabelText('Set placement for t00')).toBeInTheDocument();
	});
	it('shows a title MakeMKV cannot rip as text, with no dropdowns, keeping Revert for a hand-set one', () => {
		rows([row('queued', { unrippable: true, handSet: true, pickValue: 's1e1' })]);
		expect(screen.queryByLabelText('Set placement for t00')).toBeNull();
		expect(screen.queryByLabelText('Season for t00')).toBeNull();
		expect(within(screen.getAllByRole('row')[1]).getByText('S01E01')).toBeInTheDocument();
		expect(screen.getByRole('button', { name: 'Revert' })).toBeInTheDocument();
	});
	it('saves Not placed picked on a placed row, and nothing for an unplaced one', async () => {
		const h = rows([
			row('queued', { origin: auto, pickValue: 's1e1' }),
			row('queued', { trackId: 'trk_1', ref: 't01', code: 'Not placed', name: '', episode: null, pickValue: '' })
		]);
		await fireEvent.change(screen.getByLabelText('Set placement for t00'), { target: { value: '' } });
		expect(h.onpick).toHaveBeenCalledWith('trk_0', '');
		await fireEvent.change(screen.getByLabelText('Set placement for t01'), { target: { value: '' } });
		expect(h.onpick).toHaveBeenCalledTimes(1);
	});
	it('shows the placement as text where it cannot be changed', () => {
		rows([row('queued', { origin: auto })], { optionsFor: null });
		expect(screen.queryByLabelText('Set placement for t00')).toBeNull();
		expect(within(screen.getAllByRole('row')[1]).getByText('S01E01')).toBeInTheDocument();
	});
	it('hands Revert the row it is shown on', async () => {
		const handSet = row('queued', { origin: { kind: 'you', source: null }, handSet: true });
		const h = rows([handSet]);
		await fireEvent.click(screen.getByRole('button', { name: 'Revert' }));
		expect(h.onrevert).toHaveBeenCalledWith(handSet);
	});
	it('saves an output name on Enter', async () => {
		const h = rows([row('queued', { origin: auto })]);
		await fireEvent.click(screen.getByRole('button', { name: 'Edit Output name for t00' }));
		const input = screen.getByLabelText('Output name for t00');
		await fireEvent.input(input, { target: { value: 'My pilot' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		expect(h.onrename).toHaveBeenCalledWith('trk_0', 'My pilot');
	});
	it('saves an output name on blur, and Escape restores it unsaved', async () => {
		const h = rows([row('queued', { origin: auto })]);
		await fireEvent.click(screen.getByRole('button', { name: 'Edit Output name for t00' }));
		let input = screen.getByLabelText('Output name for t00');
		await fireEvent.input(input, { target: { value: 'Typed' } });
		await fireEvent.keyDown(input, { key: 'Escape' });
		expect(h.onrename).not.toHaveBeenCalled();
		expect(screen.getByRole('button', { name: 'Edit Output name for t00' })).toHaveTextContent('Show - s01e01 - Pilot');
		await fireEvent.click(screen.getByRole('button', { name: 'Edit Output name for t00' }));
		input = screen.getByLabelText('Output name for t00');
		await fireEvent.input(input, { target: { value: 'Blurred' } });
		await fireEvent.blur(input);
		expect(h.onrename).toHaveBeenCalledWith('trk_0', 'Blurred');
	});
	it('leaves every cell read-only without the choices (guest, preview)', () => {
		rows([row('queued', { origin: auto, handSet: true })], { optionsFor: null });
		expect(screen.queryByRole('button', { name: /^Edit / })).toBeNull();
		expect(screen.queryByRole('button', { name: 'Revert' })).toBeNull();
		expect(within(screen.getByRole('table')).getByText('Show - s01e01 - Pilot')).toBeInTheDocument();
	});
});

describe('EpisodeRows next episode', () => {
	const unplaced = () => row('queued', { code: 'Not placed', name: '', episode: null, pickValue: '' });
	const edit = async (suggestFor: (r: EpisodeRow) => string | null, r = unplaced()) => {
		const handlers = rows([r], {
			suggestFor,
			optionsFor: () => [
				{ value: 's1e2', label: 'E02 Second' },
				{ value: 'extra', label: 'Extra' }
			]
		});
		return { handlers, select: screen.getByLabelText('Set placement for t00') as HTMLSelectElement };
	};
	/** Opening the list: the press that drops it down. */
	const openList = (select: HTMLSelectElement) => fireEvent.mouseDown(select);
	const leave = (select: HTMLSelectElement) => fireEvent.focusOut(select, { relatedTarget: document.body });

	it('shows Not placed, filling nothing in, and leaving saves nothing', async () => {
		const { handlers, select } = await edit(() => 's1e2');
		expect(select.value).toBe('');
		await fireEvent.focusIn(select);
		await leave(select);
		expect(handlers.onpick).not.toHaveBeenCalled();
	});

	it('jumps to the suggested episode when the list opens, without saving it', async () => {
		const { handlers, select } = await edit(() => 's1e2');
		await openList(select);
		expect(select.value).toBe('s1e2');
		expect(handlers.onpick).not.toHaveBeenCalled();
	});

	it.each([
		['Enter', (s: HTMLSelectElement) => fireEvent.keyDown(s, { key: 'Enter' })],
		['a click on its option', (s: HTMLSelectElement) => fireEvent.click(s.querySelector('option[value="s1e2"]')!)],
		['clicking away', leave]
	])('saves the suggestion on %s once the list was opened', async (_, act) => {
		const { handlers, select } = await edit(() => 's1e2');
		await openList(select);
		await act(select);
		expect(handlers.onpick).toHaveBeenCalledTimes(1);
		expect(handlers.onpick).toHaveBeenCalledWith('trk_0', 's1e2');
	});

	it('saves the suggestion on the click that closes the list, where the click lands on the select', async () => {
		const { handlers, select } = await edit(() => 's1e2');
		await openList(select);
		await fireEvent.click(select);
		expect(handlers.onpick).not.toHaveBeenCalled();
		await fireEvent.click(select);
		expect(handlers.onpick).toHaveBeenCalledWith('trk_0', 's1e2');
	});

	it('saves another episode picked from the list, and only that', async () => {
		const { handlers, select } = await edit(() => 's1e2');
		await openList(select);
		await fireEvent.change(select, { target: { value: 'extra' } });
		await leave(select);
		expect(handlers.onpick).toHaveBeenCalledTimes(1);
		expect(handlers.onpick).toHaveBeenCalledWith('trk_0', 'extra');
	});

	it('cancels on Escape: back to Not placed, saving nothing', async () => {
		const { handlers, select } = await edit(() => 's1e2');
		await openList(select);
		await fireEvent.keyDown(select, { key: 'Escape' });
		expect(select.value).toBe('');
		await leave(select);
		expect(handlers.onpick).not.toHaveBeenCalled();
	});

	it('leaves a placed row on its own episode and saves nothing for it', async () => {
		const { handlers, select } = await edit(() => 's1e5', row('queued', { pickValue: 's1e2' }));
		await openList(select);
		expect(select.value).toBe('s1e2');
		await fireEvent.keyDown(select, { key: 'Enter' });
		await leave(select);
		expect(handlers.onpick).not.toHaveBeenCalled();
	});

	it('opens on Not placed and saves nothing when there is no suggestion', async () => {
		const { handlers, select } = await edit(() => null);
		await openList(select);
		expect(select.value).toBe('');
		await fireEvent.keyDown(select, { key: 'Enter' });
		await leave(select);
		expect(handlers.onpick).not.toHaveBeenCalled();
	});

	it('jumps nowhere on a press of another button, which opens no list', async () => {
		const { handlers, select } = await edit(() => 's1e2');
		await fireEvent.mouseDown(select, { button: 2 });
		expect(select.value).toBe('');
		await leave(select);
		expect(handlers.onpick).not.toHaveBeenCalled();
	});

	it('saves nothing for a click on a list that jumped nowhere', async () => {
		const { handlers, select } = await edit(() => null);
		await openList(select);
		await fireEvent.click(select);
		await fireEvent.click(select);
		expect(handlers.onpick).not.toHaveBeenCalled();
	});

	it('keeps the suggestion unsaved while focus moves within the row, and saves it on leaving the row', async () => {
		const { handlers, select } = await edit(() => 's1e2');
		await openList(select);
		await fireEvent.focusOut(select, { relatedTarget: screen.getByLabelText('Season for t00') });
		expect(handlers.onpick).not.toHaveBeenCalled();
		await leave(select);
		expect(handlers.onpick).toHaveBeenCalledWith('trk_0', 's1e2');
	});

	it('saves nothing on leaving when the select no longer holds the suggestion', async () => {
		const { handlers, select } = await edit(() => 's1e2');
		await openList(select);
		select.value = 'extra';
		await leave(select);
		expect(handlers.onpick).not.toHaveBeenCalled();
	});
});

describe('EpisodeRows placement saves', () => {
	const options = [
		{ value: 's1e2', label: 'E02 Second' },
		{ value: 's1e3', label: 'E03 Third' }
	];
	const unplaced = (n: number) =>
		row('queued', { trackId: `trk_${n}`, ref: `t0${n}`, code: 'Not placed', name: '', episode: null, pickValue: '' });
	const selectOf = (ref: string) => screen.getByLabelText(`Set placement for ${ref}`) as HTMLSelectElement;
	const saved = () => new Promise((r) => setTimeout(r, 0));
	function draw(list: EpisodeRow[], onpick: (trackId: string, value: string) => unknown) {
		const props = { job: createJob(), rows: list, optionsFor: () => options, suggestFor: () => 's1e2', onpick };
		return renderComponent(EpisodeRows, props);
	}

	it('puts a picked episode back on the saved one when the save fails', async () => {
		// A failed save reloads nothing: the row still holds its old placement.
		draw([row('queued', { pickValue: 's1e2' })], () => Promise.resolve(false));
		await fireEvent.change(selectOf('t00'), { target: { value: 's1e3' } });
		await saved();
		expect(selectOf('t00').value).toBe('s1e2');
	});

	it('puts a suggestion back on Not placed when its save fails', async () => {
		const onpick = vi.fn(() => Promise.resolve(false));
		draw([unplaced(0)], onpick);
		await fireEvent.mouseDown(selectOf('t00'));
		await fireEvent.keyDown(selectOf('t00'), { key: 'Enter' });
		expect(onpick).toHaveBeenCalledWith('trk_0', 's1e2');
		await saved();
		expect(selectOf('t00').value).toBe('');
	});

	it('shows the placement the reloaded row holds once the save is in', async () => {
		const placed = { ...unplaced(0), pickValue: 's1e3' };
		const { rerender } = draw([unplaced(0)], () => rerender({ rows: [placed] }));
		await fireEvent.change(selectOf('t00'), { target: { value: 's1e3' } });
		await saved();
		expect(selectOf('t00').value).toBe('s1e3');
	});

	it('leaves a row alone that the reload took away', async () => {
		const { rerender } = draw([unplaced(0)], () => rerender({ rows: [] }));
		const select = selectOf('t00');
		await fireEvent.change(select, { target: { value: 's1e3' } });
		await saved();
		expect(select.value).toBe('s1e3');
		expect(screen.queryByLabelText('Set placement for t00')).toBeNull();
	});

	it('suggests nothing on another row while a save is in flight, and again once it is in', async () => {
		let settle = () => {};
		const onpick = vi.fn(() => new Promise<void>((r) => (settle = r)));
		draw([unplaced(0), unplaced(1)], onpick);
		await fireEvent.mouseDown(selectOf('t00'));
		await fireEvent.keyDown(selectOf('t00'), { key: 'Enter' });
		expect(onpick).toHaveBeenCalledWith('trk_0', 's1e2');
		// The rows have not reloaded: the suggestion would be the episode just saved.
		await fireEvent.mouseDown(selectOf('t01'));
		expect(selectOf('t01').value).toBe('');
		settle();
		await saved();
		await fireEvent.mouseDown(selectOf('t01'));
		expect(selectOf('t01').value).toBe('s1e2');
	});

	it('keeps a suggestion when another row loses focus to its list', async () => {
		const onpick = vi.fn();
		draw([row('queued', { pickValue: 's1e3' }), unplaced(1)], onpick);
		await fireEvent.mouseDown(selectOf('t01'));
		await fireEvent.focusOut(selectOf('t00'), { relatedTarget: selectOf('t01') });
		expect(onpick).not.toHaveBeenCalled();
		await fireEvent.click(selectOf('t01').querySelector('option[value="s1e2"]')!);
		expect(onpick).toHaveBeenCalledWith('trk_1', 's1e2');
	});
});
