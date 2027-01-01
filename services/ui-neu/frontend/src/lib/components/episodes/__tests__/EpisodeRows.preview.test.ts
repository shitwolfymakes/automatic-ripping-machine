// The Match Episodes rows with a preview on screen: the placement now against the one the apply leaves, and the
// output names after the apply.
// The branches left uncovered in EpisodeRows.svelte are the `?? ''` arms Svelte compiles around each template
// interpolation; they cannot run, since every interpolated value here is a string.
import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, cleanup, within } from '$lib/testing/render';
import EpisodeRows from '../EpisodeRows.svelte';
import type { EpisodeRow } from '../../../episodes/episode-model';
import { namesOf, type OutputNames } from '../../../episodes/output-names';
import { createJob } from '../../../__fixtures__/job';

afterEach(cleanup);

const row = (i: number, o: Partial<EpisodeRow> = {}): EpisodeRow => ({
	trackId: `trk_${i}`,
	ref: `t0${i}`,
	length: '51:12',
	code: `S01E0${i + 1}`,
	name: `Ep ${i + 1}`,
	origin: { kind: 'auto', source: 'placement:episode_runtime:tmdb' },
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
	seconds: 3072,
	excluded: false,
	status: 'queued',
	unrippable: false,
	attempts: 0,
	pickValue: '',
	...o
});

const ROWS: EpisodeRow[] = [
	// Changes: E01 -> E02.
	row(0, { proposed: { code: 'S01E02', name: 'Ep 2', confidence: 0.81, matched: true }, changed: true }),
	// The same placement.
	row(1, { proposed: { code: 'S01E02', name: 'Ep 2', confidence: 0.88, matched: true } }),
	// Set by hand: kept.
	row(2, {
		origin: { kind: 'you', source: null },
		handSet: true,
		proposed: { code: 'S01E09', name: 'Ep 9', confidence: 0.7, matched: true }
	}),
	// Placed by TMDb, not placed by the preview, and left as it is.
	row(3, { proposed: { code: 'S01E04', name: 'Ep 4', confidence: null, matched: false } }),
	// Not placed, and not placed by the preview either.
	row(4, { code: 'Not placed', name: '', origin: { kind: 'none', source: null } })
];

const PATH = (s: string) => `TV/Show/Season 01/${s}.mkv`;
const NOW: OutputNames = namesOf({
	trk_0: PATH('Show - s01e01'),
	trk_1: PATH('Show - s01e02'),
	trk_2: PATH('Show - s01e03'),
	trk_3: PATH('Show - s01e04')
});
const AFTER: OutputNames = namesOf({
	trk_0: PATH('Show - s01e02'),
	trk_1: PATH('Show - s01e02'),
	trk_2: PATH('Show - s01e03'),
	trk_3: PATH('Show - s01e04')
});

function render(o: Record<string, unknown> = {}) {
	renderComponent(EpisodeRows, {
		job: createJob({ status: 'awaiting_review' }),
		rows: ROWS,
		output: NOW,
		proposedLabel: 'TVmaze',
		proposedNames: AFTER,
		headerSource: 'placement:episode_runtime:tmdb',
		headerLabel: 'TMDb',
		...o
	});
}

const cells = (ref: string) =>
	within(screen.getByText(ref, { selector: 'td' }).closest('tr') as HTMLElement).getAllByRole('cell');

describe('EpisodeRows preview table', () => {
	it('has the preview columns', () => {
		render();
		expect(screen.getAllByRole('columnheader').map((h) => h.textContent?.trim())).toEqual([
			'Include',
			'Placement now',
			'TVmaze proposes',
			'Output name after apply',
			'Track',
			'Length',
			'Actions'
		]);
	});

	it('shows a changed proposal with its code, name, mark and score', () => {
		render();
		const proposes = cells('t00')[2];
		expect(proposes).toHaveAttribute('data-changed', 'true');
		expect(proposes).toHaveTextContent('S01E02');
		expect(proposes).toHaveTextContent('Ep 2');
		expect(within(proposes).getByText('changed')).toHaveClass('chip', 'chip-warning');
		expect(proposes).toHaveTextContent('0.81');
	});

	it('reads the same placement as same, with its score', () => {
		render();
		const proposes = cells('t01')[2];
		expect(proposes).toHaveAttribute('data-changed', 'false');
		expect(proposes.textContent?.replace(/\s+/g, ' ').trim()).toBe('same 0.88');
	});

	it('reads a hand-set row as kept, set by you', () => {
		render();
		const proposes = cells('t02')[2];
		expect(proposes).toHaveTextContent('kept, set by you');
		expect(within(proposes).getByText('you')).toHaveClass('chip-success');
		expect(proposes).not.toHaveTextContent('S01E09');
	});

	it('reads a placed row the source does not place as not placed by it, naming the keeper', () => {
		render();
		expect(cells('t03')[2].textContent?.trim()).toBe('not placed by TVmaze, TMDb keeps it');
	});

	it('reads an unplaced row the source leaves unplaced as same', () => {
		render();
		expect(cells('t04')[2].textContent?.trim()).toBe('same');
	});

	it('shows the placement now with its marks in one cell', () => {
		render();
		const now = cells('t02')[1];
		expect(now).toHaveTextContent('S01E03');
		expect(within(now).getByText('you')).toBeInTheDocument();
	});

	it('shows each output name after the apply, the changed ones marked', () => {
		render();
		const changed = within(cells('t00')[3]).getByText('Show - s01e02');
		expect(changed).toHaveAttribute('data-renamed', 'true');
		expect(changed.parentElement).toHaveAttribute('title', PATH('Show - s01e02'));
		expect(within(cells('t01')[3]).getByText('Show - s01e02')).toHaveAttribute('data-renamed', 'false');
	});

	it("shows the folder of an output name the apply files outside the others' folder", () => {
		const apart = namesOf({ trk_0: PATH('Show - s01e02'), trk_1: 'TV/Show/Extras/Show - extra.mkv' });
		render({ proposedNames: apart });
		expect(cells('t00')[3].textContent?.replace(/\s+/g, ' ').trim()).toBe('Season 01/ Show - s01e02');
		expect(cells('t01')[3].textContent?.replace(/\s+/g, ' ').trim()).toBe('Extras/ Show - extra');
	});

	it('shows a row the apply takes the episode off as changed, with no name or score', () => {
		const dropped = row(3, { proposed: { code: 'Extra', name: '', confidence: null, matched: false }, changed: true });
		render({ rows: [dropped] });
		const proposes = cells('t03')[2];
		expect(proposes).toHaveAttribute('data-changed', 'true');
		expect(proposes.textContent?.replace(/\s+/g, ' ').trim()).toBe('Extra changed');
	});

	it('reads a track the apply leaves unnamed as "-"', () => {
		render();
		expect(cells('t04')[3]).toHaveTextContent('-');
	});

	it('keeps the editable output names when the preview names none', () => {
		render({ proposedNames: null });
		expect(screen.getByRole('columnheader', { name: 'Output name after apply' })).toBeInTheDocument();
		expect(cells('t00')[3]).toHaveTextContent('Show - s01e01');
		expect(cells('t00')[3].querySelector('[data-renamed]')).toBeNull();
	});

	it('without a preview has the usual columns', () => {
		render({ proposedLabel: null, proposedNames: null });
		expect(screen.getAllByRole('columnheader').map((h) => h.textContent?.trim())).toEqual([
			'Include',
			'Placement',
			'Match',
			'Output name',
			'Track',
			'Length',
			'Actions'
		]);
	});
});
