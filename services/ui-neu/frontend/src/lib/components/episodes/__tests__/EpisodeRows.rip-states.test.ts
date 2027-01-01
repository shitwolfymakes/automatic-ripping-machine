// Every rip state of an episode row, end to end: the Include box (locked only for a title the server refuses to
// tick: skipped or cancelled), the Match-column mark and its tone, and the Output name cell, on the desktop
// table and on the phone cards.
import { describe, it, expect, afterEach, vi } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent, within } from '$lib/testing/render';
import EpisodeRows from '../EpisodeRows.svelte';
import type { EpisodeRow } from '../../../episodes/episode-model';
import type { JobView, RipInvocation, TrackStatus } from '$lib/types/api.gen';
import { createJob, plan } from '../../../__fixtures__/job';

afterEach(cleanup);

const TMDB = 'placement:episode_runtime:tmdb';
const OUTPUT = {
	session: 'TV',
	folder: 'TV/Show/Season 01/',
	names: new Map([
		['trk_0', { prefix: '', stem: 'Show - s01e01 - Pilot', path: 'TV/Show/Season 01/Show - s01e01 - Pilot.mkv' }]
	])
};

const row = (status: TrackStatus, excluded: boolean, seconds: number | null, o: Partial<EpisodeRow> = {}) =>
	({
		trackId: 'trk_0',
		ref: 't00',
		length: '10:00',
		code: 'S01E01',
		name: 'Pilot',
		origin: { kind: 'auto', source: TMDB },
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
		seconds,
		excluded,
		status,
		unrippable: false,
		attempts: 0,
		pickValue: '',
		...o
	}) satisfies EpisodeRow;

/** A disc waiting for Start with the plan the backend sends; null while MakeMKV's titles are awaited. */
const beforeStart = (reads: RipInvocation | null) =>
	createJob({ status: 'awaiting_review', rip_method: 'auto', rip_plan: reads && plan(reads) });
const ripping = (rip_invocation: JobView['rip_invocation']) =>
	createJob({ status: 'ripping', rip_invocation, metadata_json: { rip_min_length_seconds: 120 } });
const ripped = (rip_invocation: JobView['rip_invocation']) =>
	createJob({ status: 'ripped', rip_invocation, metadata_json: { rip_min_length_seconds: 120 } });

type Tone = 'ripping' | 'failed' | 'note';
interface Case {
	state: string;
	row: EpisodeRow;
	job: JobView;
	pct?: number;
	/** The checkbox hover text, and whether it is locked. */
	box: { title: string; locked: boolean };
	mark: { text: string; tone: Tone } | null;
	/** The Output name cell's text, or 'editable' for the name field. */
	name: string;
}

const CASES: Case[] = [
	{
		state: 'before Start, ticked',
		row: row('queued', false, 3000),
		job: beforeStart('per_title'),
		box: { title: 'Rip and transcode this title', locked: false },
		mark: null,
		name: 'editable'
	},
	{
		state: 'before Start, unticked, single titles',
		row: row('queued', true, 3000),
		job: beforeStart('per_title'),
		box: { title: 'Rip and transcode this title', locked: false },
		mark: { text: 'skipped at Start', tone: 'note' },
		name: 'Not transcoded'
	},
	{
		state: 'before Start, unticked, no plan yet',
		row: row('queued', true, 3000),
		job: beforeStart(null),
		box: { title: 'Include this title in the transcode', locked: false },
		mark: null,
		name: 'Not transcoded'
	},
	{
		state: 'before Start, unticked, full disc',
		row: row('queued', true, 3000),
		job: beforeStart('mkv_all'),
		box: { title: 'Include this title in the transcode', locked: false },
		mark: { text: 'rips, not transcoded', tone: 'note' },
		name: 'Not transcoded'
	},
	{
		state: 'ripping',
		row: row('in_progress', false, 3000),
		job: ripping('per_title'),
		pct: 42,
		box: { title: 'Include this title in the transcode', locked: false },
		mark: { text: 'ripping 42%', tone: 'ripping' },
		name: 'editable'
	},
	{
		state: 'per-title rip, unticked at Start',
		row: row('skipped', true, 3000),
		job: ripped('per_title'),
		box: { title: 'Not ripped: unticked before a per-title rip reached it, or cancelled', locked: true },
		mark: { text: 'not ripped', tone: 'note' },
		name: 'No file'
	},
	{
		state: 'cancelled',
		row: row('cancelled', true, 3000),
		job: ripped('per_title'),
		box: { title: 'Not ripped: unticked before a per-title rip reached it, or cancelled', locked: true },
		mark: { text: 'not ripped', tone: 'note' },
		name: 'No file'
	},
	{
		state: 'full-disc rip, unticked',
		row: row('done', true, 3000),
		job: ripped('mkv_all'),
		box: { title: 'Include this title in the transcode', locked: false },
		mark: { text: 'ripped, not transcoded', tone: 'note' },
		name: 'editable'
	},
	{
		state: 'full-disc rip, under the minimum',
		row: row('failed', true, 45),
		job: ripped('mkv_all'),
		box: { title: 'Include this title in the transcode', locked: false },
		mark: { text: 'not ripped: under 2:00', tone: 'note' },
		name: 'No file'
	},
	{
		state: 'rip failed',
		row: row('failed', false, 3000),
		job: ripped('per_title'),
		box: { title: 'Include this title in the transcode', locked: false },
		mark: { text: 'rip failed', tone: 'failed' },
		name: 'editable'
	}
];

function render(c: Case, phone: boolean) {
	renderComponent(EpisodeRows, {
		job: c.job,
		rows: [c.row],
		output: OUTPUT,
		phone,
		headerSource: TMDB,
		headerLabel: 'TMDb',
		optionsFor: () => [{ value: 's1e2', label: 'E02 Second' }],
		seasons: [1],
		onexclude: vi.fn(),
		onpick: vi.fn(),
		onrename: vi.fn(),
		ripPct: () => c.pct ?? null
	});
}

function expectTone(el: HTMLElement, tone: Tone) {
	if (tone === 'failed') expect(el).toHaveClass('chip', 'chip-sm', 'chip-danger');
	if (tone === 'ripping') {
		expect(el).toHaveClass('chip', 'chip-sm');
		expect(el.className).not.toMatch(/chip-(danger|warning|success|info)/);
	}
	if (tone === 'note') {
		expect(el).toHaveClass('episode-rows-muted');
		expect(el).not.toHaveClass('chip');
	}
}

function expectState(c: Case, scope: HTMLElement, marks: HTMLElement | null, nameScope: HTMLElement) {
	const box = within(scope).getByRole('checkbox', { name: 'Include t00' });
	expect(box).toHaveAttribute('title', c.box.title);
	if (c.box.locked) expect(box).toBeDisabled();
	else expect(box).toBeEnabled();
	expect(box).toHaveProperty('checked', !c.row.excluded);

	if (c.mark) {
		const mark = within(marks!).getByText(c.mark.text);
		expectTone(mark, c.mark.tone);
	} else {
		expect(marks?.textContent?.trim() ?? '').toBe('');
	}

	const nameField = within(nameScope).queryByRole('button', { name: 'Edit Output name for t00' });
	if (c.name === 'editable') {
		expect(nameField).toHaveTextContent('Show - s01e01 - Pilot');
	} else {
		expect(nameField).toBeNull();
		expect(within(nameScope).getByText(c.name)).toHaveClass('episode-rows-muted');
	}
	// Placement stays editable in every state, so a later rip is already named.
	expect(within(scope).getByLabelText('Set placement for t00')).toBeInTheDocument();
}

describe('EpisodeRows rip states on the table', () => {
	it.each(CASES.map((c) => [c.state, c] as const))('%s', (_, c) => {
		render(c, false);
		const tr = screen.getAllByRole('row')[1];
		const cells = within(tr).getAllByRole('cell');
		expectState(c, tr, cells[2], cells[3]);
	});
});

describe('EpisodeRows rip states on the phone cards', () => {
	it.each(CASES.map((c) => [c.state, c] as const))('%s', (_, c) => {
		render(c, true);
		const card = screen.getByRole('listitem');
		expectState(c, card, card.querySelector<HTMLElement>('.episode-rows-marks'), card);
	});
});

describe('EpisodeRows rip-state marks beside placement marks', () => {
	const failedGuess = row('failed', false, 3000, {
		origin: { kind: 'guess', source: TMDB },
		confidence: 0.5,
		skip: true,
		duplicateOf: 't04'
	});

	it.each([false, true])('puts the rip state first (phone %s)', (phone) => {
		render({ ...CASES[CASES.length - 1], row: failedGuess }, phone);
		const marks = document.querySelector<HTMLElement>('.episode-rows-marks')!;
		const texts = [...marks.children].map((c) => c.textContent?.trim());
		expect(texts).toEqual(['rip failed', 'guess 0.50', 'skip?', 'same episode as t04']);
	});

	it('shows rip-state marks while a matcher runs, but no placement marks', () => {
		renderComponent(EpisodeRows, {
			job: ripped('per_title'),
			rows: [failedGuess],
			matching: true,
			headerSource: TMDB
		});
		expect(screen.getByText('rip failed')).toBeInTheDocument();
		expect(screen.queryByText('guess 0.50')).toBeNull();
		expect(screen.queryByText('skip?')).toBeNull();
	});

	it("opens a locked row's placement editor and saves a pick", async () => {
		const onpick = vi.fn();
		renderComponent(EpisodeRows, {
			job: ripped('per_title'),
			rows: [row('skipped', true, 3000)],
			headerSource: TMDB,
			optionsFor: () => [{ value: 's1e2', label: 'E02 Second' }],
			seasons: [1],
			onexclude: vi.fn(),
			onpick
		});
		expect(screen.getByRole('checkbox', { name: 'Include t00' })).toBeDisabled();
		await fireEvent.change(screen.getByLabelText('Set placement for t00'), { target: { value: 's1e2' } });
		expect(onpick).toHaveBeenCalledWith('trk_0', 's1e2');
	});

	it('shows "ripping" with no percent before the first report, and asks only for a row being ripped', () => {
		const ripPct = vi.fn((_row: EpisodeRow): number | null => null);
		renderComponent(EpisodeRows, {
			job: ripping('per_title'),
			rows: [row('in_progress', false, 3000), row('queued', false, 3000, { trackId: 'trk_1', ref: 't01' })],
			headerSource: TMDB,
			ripPct
		});
		expect(screen.getByText('ripping')).toHaveClass('chip');
		expect(ripPct.mock.calls.every(([r]) => r.trackId === 'trk_0')).toBe(true);
		expect(ripPct).toHaveBeenCalled();
	});

	it('locks a title MakeMKV did not list, skipped at rip-start, and says why it has no file', () => {
		// Its row has no placement dropdowns, so it is not one of the table cases above.
		const c: Case = {
			state: 'skipped, not listed',
			row: row('skipped', true, 3000, { unrippable: true }),
			job: ripped('mkv_all'),
			box: { title: "Not in MakeMKV's list", locked: true },
			mark: { text: "can't rip", tone: 'note' },
			name: 'No file'
		};
		render(c, false);
		const box = screen.getByRole('checkbox', { name: 'Include t00' });
		expect(box).toBeDisabled();
		expect(box).toHaveAttribute('title', "Not in MakeMKV's list");
		expect(screen.getByText("can't rip")).toHaveAttribute('title', "Not in MakeMKV's list");
		expect(screen.getByText('No file')).toBeInTheDocument();
		expect(screen.queryByLabelText('Set placement for t00')).toBeNull();
	});

	it('shows the include state as text, with no lock, for a guest', () => {
		renderComponent(EpisodeRows, { job: ripped('per_title'), rows: [row('skipped', true, 3000)], headerSource: TMDB });
		expect(screen.queryByRole('checkbox')).toBeNull();
		expect(screen.getByText('Excluded')).toBeInTheDocument();
		expect(screen.getByText('not ripped')).toBeInTheDocument();
	});
});
