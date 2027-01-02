// Open arms the coverage tool reports in TitleGroupTable.svelte are the compiler's `?? ''` fallbacks of
// interpolated text and attributes: the group's `{name}` (twice) and `Rip every title in {name}`, the
// heading's `{group.ripping} of {group.total}`, a row's `{reason}`, `{label.text}` and
// `Include track {track.index}`; none of these is null where it renders.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent, waitFor, within } from '$lib/testing/render';
import { clearTrackTitle, patchJob, searchMetadata, updateTrack } from '$lib/api/jobs';
import TitleGroupTable from '../TitleGroupTable.svelte';
import TitleFamilyLine from '../TitleFamilyLine.svelte';
import TitleGroupTableHarness from './TitleGroupTableHarness.svelte';
import TitleFamilyLineHarness from './TitleFamilyLineHarness.svelte';
import { groupTitles, type GroupKey } from '$lib/jobs/title-groups';
import type { JobView, ProviderRecordView, TrackView } from '$lib/types/api.gen';
import { createJob, createTrack } from '../../../__fixtures__/job';
import { johnWickTracks } from '$lib/__fixtures__/john-wick';
import { avatarDisc1Tracks } from '$lib/__fixtures__/avatar-ce-disc1';
import { measureAsCutOff } from '$lib/testing/cut-off';

vi.mock('$lib/stores/auth', async () => {
	const { readable } = await import('svelte/store');
	return { isAdmin: readable(true), isAuthenticated: readable(true), authStore: readable({ role: 'admin' }) };
});

vi.mock('$lib/api/jobs', () => ({
	fetchMatchDetails: vi.fn(() => Promise.resolve({ candidates: [] })),
	updateTrack: vi.fn(() => Promise.resolve({})),
	patchJob: vi.fn(() => Promise.resolve({})),
	clearTrackTitle: vi.fn(),
	searchMetadata: vi.fn(),
	fetchMediaDetail: vi.fn()
}));

const job = createJob({
	id: 'job_john_wick',
	media_type: 'movie',
	title: 'John Wick',
	year: 2014,
	status: 'awaiting_review',
	rip_method: 'per_title'
});

function show(key: GroupKey, tracks: TrackView[] = johnWickTracks(), canEdit = true, j: JobView = job) {
	const onrefresh = vi.fn();
	const group = groupTitles(tracks).find((g) => g.key === key)!;
	renderComponent(TitleGroupTable, { props: { group, job: j, tracks, canEdit, isTv: false, onrefresh } });
	return onrefresh;
}

const bodyRows = () => screen.getAllByRole('row').slice(1);
const openNotContent = () => fireEvent.click(screen.getByRole('button', { name: /Not content/ }));
const familyOf = (kind: string) => screen.getAllByTestId('title-family').find((f) => f.dataset.kind === kind)!;
const toggleOf = (kind: string) => within(familyOf(kind)).getAllByRole('button')[0];
const rowOf = (index: number) => bodyRows().find((r) => within(r).queryByText(String(index), { selector: 'td' }))!;

beforeEach(() => {
	vi.mocked(patchJob).mockResolvedValue({} as never);
});
afterEach(() => {
	cleanup();
	vi.clearAllMocks();
});

describe('TitleGroupTable', () => {
	it('renders the film first with its reason', () => {
		show('feature');
		const first = bodyRows()[0];
		expect(first).toHaveTextContent('John Wick (2014)');
		expect(first).toHaveTextContent('Kept out of 299 playlists with the same clips, because MakeMKV lists it first.');
		expect(within(first).getByRole('link', { name: 'Choose another' })).toBeInTheDocument();
	});

	it('gives no reason to an extra pointed at only by a copy and a repeat', () => {
		// The backend once sent one for #132; the card still leaves it out, as the extra has no decoys.
		const tracks = johnWickTracks().map((t) =>
			t.index === 132 ? { ...t, title_class_reason: 'first_listed' as const } : t
		);
		show('extras', tracks);
		expect(within(rowOf(132)).queryByTestId('track-reason')).toBeNull();
	});

	it('heading counts "1 of 302 titles rip"', () => {
		show('feature');
		expect(screen.getByRole('heading', { name: /Feature/ })).toBeInTheDocument();
		expect(screen.getByText('1 of 302 titles rip')).toBeInTheDocument();
	});

	it('the movie table has an Edition column after Title', () => {
		show('feature');
		const headers = screen.getAllByRole('columnheader').map((h) => h.textContent?.trim());
		expect(headers).toEqual(['#', 'Title', 'Edition', 'Category', 'Length', 'Size', 'Rip', 'Source']);
	});

	it('a cut-off title gets a hidden tooltip with the full title', () => {
		const restore = measureAsCutOff();
		try {
			show('feature');
			const tip = bodyRows()[0].querySelector<HTMLElement>('.tooltip')!;
			expect(tip).toHaveTextContent('John Wick (2014)');
			expect(tip).toHaveAttribute('aria-hidden', 'true');
			// The cell is the anchor, so focusing its look-up button shows the tooltip too.
			const cell = tip.parentElement!;
			expect(cell.tagName).toBe('TD');
			expect(cell).toHaveClass('has-tooltip');
			const search = within(cell).getByRole('button', { name: 'Search title' });
			expect(cell).toContainElement(search);
			expect(search.querySelector('svg')).toHaveAttribute('data-icon', 'search');
			expect(search.querySelector('svg')).toHaveClass('h-3.5', 'w-3.5');
			// The cut-off text is a block box (title-group-title), so it can be cut off at all.
			expect(cell.querySelector('.truncate')).toHaveClass('title-group-title');
		} finally {
			restore();
		}
	});

	it('a title that fits has no tooltip', () => {
		show('feature');
		expect(bodyRows()[0].querySelector('.tooltip')).toBeNull();
	});

	it('names a version in its Edition cell', () => {
		const tracks = johnWickTracks().map((t) => (t.index === 1 ? { ...t, edition: 'Theatrical cut' } : t));
		show('feature', tracks);
		expect(within(rowOf(1)).getByRole('textbox', { name: 'Edition name' })).toHaveValue('Theatrical cut');
		expect(within(rowOf(1)).getByRole('textbox', { name: 'Edition name' }).closest('td')).toBe(
			rowOf(1).querySelectorAll('td')[2]
		);
	});

	it('saves a name typed in the Edition cell to its own track and refreshes', async () => {
		const tracks = johnWickTracks().map((t) => (t.index === 1 ? { ...t, edition: 'Theatrical cut' } : t));
		const onrefresh = show('feature', tracks);
		const input = within(rowOf(1)).getByRole('textbox', { name: 'Edition name' });
		await fireEvent.input(input, { target: { value: 'Extended' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		const id = tracks.find((t) => t.index === 1)!.id;
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_john_wick', id, { edition: 'Extended' }));
		await waitFor(() => expect(onrefresh).toHaveBeenCalled());
	});

	it('keeps the box, with Revert, on a title that is not a version once its name was cleared', () => {
		const tracks = johnWickTracks().map((t) =>
			t.index === 132 ? { ...t, edition: '', identity_provenance: { edition: 'manual' } } : t
		);
		show('extras', tracks);
		expect(within(rowOf(132)).getByRole('textbox', { name: 'Edition name' })).toHaveValue('');
		expect(within(rowOf(132)).getByRole('button', { name: "Revert to the disc's edition name" })).toBeInTheDocument();
	});

	it('shows the name as text once the transcode has started', () => {
		const tracks = johnWickTracks().map((t) => (t.index === 1 ? { ...t, edition: 'Theatrical cut' } : t));
		const started = { ...job, status: 'ripped', transcode_progress: { state: 'done' } } as JobView;
		show('feature', tracks, true, started);
		expect(within(rowOf(1)).queryByRole('textbox', { name: 'Edition name' })).toBeNull();
		expect(rowOf(1).querySelectorAll('td')[2]).toHaveTextContent('Theatrical cut');
	});

	it('leaves the Edition cell empty for a title that is not a version', () => {
		show('extras');
		expect(within(rowOf(132)).queryByRole('textbox', { name: 'Edition name' })).toBeNull();
		expect(rowOf(132).querySelectorAll('td')).toHaveLength(8);
	});

	it('year has a space', () => {
		show('feature');
		expect(screen.getByText('John Wick (2014)')).toBeInTheDocument();
		expect(screen.queryByText(/John Wick\(2014\)/)).toBeNull();
	});

	it('names an extra by its playlist, with its length and size', () => {
		show('extras');
		const row = rowOf(132);
		expect(row).toHaveTextContent('SF_also_from_lge_0');
		expect(row).toHaveTextContent('8m 1s');
		expect(within(row).getByRole('combobox', { name: 'Category for track 132' })).toBeInTheDocument();
	});

	it("unlisted rows say Not in MakeMKV's list and have no tick box", async () => {
		show('not-content');
		await openNotContent();
		const row = rowOf(0);
		expect(row).toHaveTextContent("Not in MakeMKV's list");
		expect(row).toHaveTextContent("Can't rip");
		expect(within(row).queryByRole('checkbox')).toBeNull();
		expect(row).toHaveTextContent('Loop');
	});

	it('decoy and copy rows have no category', () => {
		// A decoy whose film is not listed stands as a row of its own; unticked, so no category select.
		const tracks = johnWickTracks().filter((t) => t.source_ref !== '00006.mpls');
		show('feature', tracks);
		const decoy = rowOf(2);
		expect(within(decoy).queryByRole('combobox')).toBeNull();
		const copy = rowOf(72);
		expect(within(copy).queryByRole('combobox')).toBeNull();
	});

	it('no row is faded', () => {
		show(
			'feature',
			johnWickTracks().filter((t) => t.source_ref !== '00006.mpls')
		);
		for (const row of bodyRows()) expect(row).not.toHaveAttribute('data-disabled');
	});

	it('wears class labels as small badges in the Title cell', () => {
		show(
			'feature',
			johnWickTracks().filter((t) => t.source_ref !== '00006.mpls')
		);
		const label = within(rowOf(2)).getByTestId('track-class-label');
		expect(label).toHaveClass('badge', 'badge-sm');
		expect(label.closest('td')).toBe(rowOf(2).querySelectorAll('td')[1]);
	});

	it('lists each family as one line under the table', () => {
		show('feature');
		const families = screen.getAllByTestId('title-family');
		expect(families.map((f) => f.textContent?.replace(/\s+/g, ' ').trim())).toEqual([
			expect.stringContaining('1 other version of the film'),
			expect.stringContaining('298 decoy playlists and 2 copies')
		]);
	});

	it('select-all in Extras is indeterminate when 1 of the 9 is unticked, and a click ticks all 9 in one patchJob call', async () => {
		const tracks = johnWickTracks().map((t) => (t.index === 215 ? { ...t, excluded: true } : t));
		const onrefresh = show('extras', tracks);
		const all = screen.getByRole('checkbox', { name: 'Rip every title in Extras' }) as HTMLInputElement;
		expect(all.indeterminate).toBe(true);
		expect(all).not.toBeChecked();
		await fireEvent.click(all);
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(patchJob).toHaveBeenCalledWith('job_john_wick', { tracks: [{ track_id: 'trk_215', excluded: false }] });
		expect(updateTrack).not.toHaveBeenCalled();
		await waitFor(() => expect(onrefresh).toHaveBeenCalled());
	});

	it('select-all unticks every rippable kept row when all are ticked', async () => {
		show('extras');
		const all = screen.getByRole('checkbox', { name: 'Rip every title in Extras' }) as HTMLInputElement;
		expect(all).toBeChecked();
		expect(all.indeterminate).toBe(false);
		await fireEvent.click(all);
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		const edits = vi.mocked(patchJob).mock.calls[0][1].tracks!;
		expect(edits).toHaveLength(9);
		expect(edits.every((e) => e.excluded === true)).toBe(true);
	});

	it('select-all skips unlisted rows and family members', async () => {
		// The film's other version (#133) and its copies are family members; #0 and #222 are unlisted.
		const tracks = johnWickTracks().map((t) => ({ ...t, excluded: true }));
		show('feature', tracks);
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Rip every title in Feature' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledTimes(1));
		expect(patchJob).toHaveBeenCalledWith('job_john_wick', { tracks: [{ track_id: 'trk_1', excluded: false }] });
	});

	it('shows a failed select-all and does not refresh', async () => {
		vi.mocked(patchJob).mockRejectedValueOnce(new Error('boom'));
		const onrefresh = show('extras');
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Rip every title in Extras' }));
		expect(await screen.findByText(/boom/)).toBeInTheDocument();
		expect(onrefresh).not.toHaveBeenCalled();
	});

	it('Not content has no select-all', async () => {
		show('not-content');
		await openNotContent();
		expect(screen.queryByRole('checkbox', { name: /Rip every title/ })).toBeNull();
		expect(screen.getByRole('columnheader', { name: 'Rip' })).toBeInTheDocument();
	});

	it('gives a guest the plain Rip header and no boxes', () => {
		show('extras', johnWickTracks(), false);
		expect(screen.queryByRole('checkbox')).toBeNull();
		expect(screen.getByRole('columnheader', { name: 'Rip' })).toBeInTheDocument();
	});

	it('the row box ticks one title', async () => {
		const onrefresh = show('extras');
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Include track 132' }));
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_john_wick', 'trk_132', { excluded: true }));
		await waitFor(() => expect(onrefresh).toHaveBeenCalled());
	});

	it('families start closed and open on click', async () => {
		show('feature');
		for (const kind of ['versions', 'left-out']) {
			expect(toggleOf(kind)).toHaveAttribute('aria-expanded', 'false');
			expect(within(familyOf(kind)).queryByRole('table')).toBeNull();
		}
		await fireEvent.click(toggleOf('left-out'));
		expect(toggleOf('left-out')).toHaveAttribute('aria-expanded', 'true');
		expect(within(familyOf('left-out')).getByRole('table')).toBeInTheDocument();
		await fireEvent.click(toggleOf('versions'));
		expect(within(familyOf('versions')).getAllByRole('radio').length).toBeGreaterThan(0);
		await fireEvent.click(toggleOf('left-out'));
		expect(within(familyOf('left-out')).queryByRole('table')).toBeNull();
	});

	it('Choose another opens the left-out list', async () => {
		Element.prototype.scrollIntoView = vi.fn();
		show('feature');
		await fireEvent.click(screen.getByRole('link', { name: 'Choose another' }));
		expect(toggleOf('left-out')).toHaveAttribute('aria-expanded', 'true');
		await waitFor(() => expect(Element.prototype.scrollIntoView).toHaveBeenCalledTimes(1));
	});

	it('the decoy list shows 5 then all', async () => {
		show('feature');
		await fireEvent.click(toggleOf('left-out'));
		const list = within(familyOf('left-out'));
		const headers = list.getAllByRole('columnheader').map((h) => h.textContent?.trim());
		expect(headers).toEqual(['#', 'Playlist', 'Length', 'Left out as', '']);
		expect(list.getAllByRole('row').slice(1)).toHaveLength(5);
		expect(list.getByText('Showing 5 of 300')).toBeInTheDocument();
		await fireEvent.click(list.getByRole('button', { name: 'Show all 300' }));
		expect(list.getAllByRole('row').slice(1)).toHaveLength(300);
		expect(list.queryByRole('button', { name: /Show all/ })).toBeNull();
	});

	it('Use as the film sends make_kept for that track and refreshes', async () => {
		const tracks = johnWickTracks();
		const onrefresh = show('feature', tracks);
		await fireEvent.click(toggleOf('left-out'));
		const row = within(familyOf('left-out'))
			.getAllByRole('row')
			.slice(1)
			.find((r) => within(r).queryByRole('button'))!;
		const index = Number(within(row).getAllByRole('cell')[0].textContent);
		const picked = tracks.find((t) => t.index === index)!;
		await fireEvent.click(within(row).getByRole('button', { name: 'Use as the film' }));
		await waitFor(() =>
			expect(patchJob).toHaveBeenCalledWith('job_john_wick', { tracks: [{ track_id: picked.id, make_kept: true }] })
		);
		await waitFor(() => expect(onrefresh).toHaveBeenCalled());
	});

	it("Use as the film shows the server's refusal and does not refresh", async () => {
		vi.mocked(patchJob).mockRejectedValueOnce(new Error('Pick one kept title per group.'));
		const onrefresh = show('feature');
		await fireEvent.click(toggleOf('left-out'));
		await fireEvent.click(within(familyOf('left-out')).getAllByRole('button', { name: 'Use as the film' })[0]);
		expect(await within(familyOf('left-out')).findByText('Pick one kept title per group.')).toHaveClass('field-error');
		expect(onrefresh).not.toHaveBeenCalled();
	});

	it('a guest sees the decoy list without Use as the film', async () => {
		show('feature', johnWickTracks(), false);
		await fireEvent.click(toggleOf('left-out'));
		expect(within(familyOf('left-out')).queryByRole('button', { name: 'Use as the film' })).toBeNull();
	});

	it("the extras' left-out list names whose copy each title is", async () => {
		show('extras');
		expect(toggleOf('left-out')).toHaveTextContent('1 copy');
		await fireEvent.click(toggleOf('left-out'));
		const row = within(familyOf('left-out')).getAllByRole('row')[1];
		expect(row).toHaveTextContent('214');
		expect(row).toHaveTextContent('Copy of #132');
		expect(screen.queryByText(/plays the same clips in the same order/)).toBeNull();
	});

	it('one closed left-out list per section, however many kept titles it covers', () => {
		show('feature', avatarDisc1Tracks());
		const families = screen.getAllByTestId('title-family');
		expect(families.map((f) => f.dataset.kind)).toEqual(['left-out']);
		expect(toggleOf('left-out')).toHaveAttribute('aria-expanded', 'false');
		expect(families[0]).toHaveTextContent('6 copies');
	});

	it('draws nothing for a section left with no titles', () => {
		show('extras', avatarDisc1Tracks());
		expect(screen.queryByTestId('title-group-extras')).toBeNull();
	});

	it("keeps the card's not content closed whatever its titles' status: the card has no job rows to show", () => {
		show(
			'not-content',
			johnWickTracks().map((t) => ({ ...t, status: 'failed' as const }))
		);
		expect(screen.queryByRole('table')).toBeNull();
	});

	it("keeps the card's folds closed whatever their titles' status: the card has no job rows to show", () => {
		show(
			'feature',
			johnWickTracks().map((t) => ({ ...t, status: 'failed' as const }))
		);
		for (const family of screen.getAllByTestId('title-family')) {
			expect(within(family).queryByRole('table')).toBeNull();
		}
	});

	it('not content opens from its heading', async () => {
		show('not-content');
		const toggle = screen.getByRole('button', { name: /Not content/ });
		expect(toggle).toHaveAttribute('aria-expanded', 'false');
		expect(screen.queryByRole('table')).toBeNull();
		expect(screen.getByText('0 of 2 titles rip')).toBeInTheDocument();
		await fireEvent.click(toggle);
		expect(toggle).toHaveAttribute('aria-expanded', 'true');
		const headers = screen.getAllByRole('columnheader').map((h) => h.textContent?.trim());
		expect(headers).toEqual(['#', 'Title', 'Edition', 'Category', 'Length', 'Size', 'Rip', 'Source']);
		expect(bodyRows()).toHaveLength(2);
	});

	it('the row boxes wait while a select-all is saving', async () => {
		let settle: (v: never) => void = () => {};
		vi.mocked(patchJob).mockImplementationOnce(() => new Promise((r) => (settle = r)));
		show('extras');
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Rip every title in Extras' }));
		expect(screen.getByRole('checkbox', { name: 'Include track 132' })).toBeDisabled();
		settle({} as never);
		await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Include track 132' })).not.toBeDisabled());
	});

	describe('changed by you', () => {
		const edited = (index: number, provenance: Record<string, string>) =>
			johnWickTracks().map((t) => (t.index === index ? { ...t, identity_provenance: provenance } : t));
		const reset = () => screen.queryByRole('button', { name: "Reset to the session's rule" });

		it('marks a hand-edited title and resets the group with its manual fields', async () => {
			const tracks = edited(132, { excluded: 'manual', role: 'manual', title: 'manual' });
			const onrefresh = show('extras', tracks);
			const badge = within(rowOf(132)).getByText('Changed by you');
			expect(badge).toHaveClass('badge', 'badge-sm', 'badge-warning');
			expect(
				within(screen.getByRole('heading')).getByRole('button', { name: "Reset to the session's rule" })
			).toHaveClass('btn-link');
			await fireEvent.click(reset()!);
			const id = tracks.find((t) => t.index === 132)!.id;
			await waitFor(() =>
				expect(patchJob).toHaveBeenCalledWith('job_john_wick', {
					tracks: [{ track_id: id, revert_fields: ['excluded', 'role'] }]
				})
			);
			await waitFor(() => expect(onrefresh).toHaveBeenCalled());
		});

		it('has no mark or reset for the kept-title pick or a source-set field', () => {
			show('extras', edited(132, { title_class: 'manual', excluded: 'tmdb' }));
			expect(screen.queryByText('Changed by you')).toBeNull();
			expect(reset()).toBeNull();
		});

		it('resets only the group the edit is in', () => {
			show('feature', edited(132, { excluded: 'manual' }));
			expect(reset()).toBeNull();
		});

		it('shows a failed reset and does not refresh', async () => {
			vi.mocked(patchJob).mockRejectedValueOnce(new Error('Not allowed now.'));
			const onrefresh = show('extras', edited(132, { excluded: 'manual' }));
			await fireEvent.click(reset()!);
			expect(await screen.findByText('Failed to reset the titles: Not allowed now.')).toHaveClass('field-error');
			expect(onrefresh).not.toHaveBeenCalled();
		});

		it("marks a family's heading when the only edit is on one of its titles", () => {
			show('feature', edited(133, { excluded: 'manual' }));
			expect(reset()).not.toBeNull();
			const badge = within(familyOf('versions')).getByTestId('family-changed');
			expect(badge).toHaveTextContent('Changed by you');
			expect(badge).toHaveClass('badge', 'badge-sm', 'badge-warning');
			expect(within(familyOf('left-out')).queryByText('Changed by you')).toBeNull();
			expect(screen.queryByTestId('track-changed')).toBeNull();
		});

		it('gives a guest the mark without the reset', () => {
			show('extras', edited(132, { excluded: 'manual' }), false);
			expect(screen.getByText('Changed by you')).toBeInTheDocument();
			expect(reset()).toBeNull();
		});
	});

	it('an extras family offers Keep this one instead of Use as the film', async () => {
		const tracks = [
			createTrack({ id: 'trk_10', index: 10, source_ref: '10', kind: 'video_title', category: 'extra' }),
			createTrack({
				id: 'trk_11',
				index: 11,
				source_ref: '11',
				kind: 'video_title',
				category: 'extra',
				title_class: 'decoy',
				title_class_ref: '10',
				excluded: true
			})
		];
		show('extras', tracks);
		await fireEvent.click(toggleOf('left-out'));
		const family = within(familyOf('left-out'));
		await fireEvent.click(family.getByRole('button', { name: 'Keep this one' }));
		expect(family.queryByRole('button', { name: 'Use as the film' })).toBeNull();
		await waitFor(() =>
			expect(patchJob).toHaveBeenCalledWith('job_john_wick', { tracks: [{ track_id: 'trk_11', make_kept: true }] })
		);
	});

	it('hides Reset when canReset is false', () => {
		const tracks = johnWickTracks().map((t) =>
			t.index === 132 ? { ...t, identity_provenance: { excluded: 'manual' } } : t
		);
		const group = groupTitles(tracks).find((g) => g.key === 'extras')!;
		renderComponent(TitleGroupTable, {
			props: { group, job, tracks, canEdit: true, canReset: false, isTv: false }
		});
		expect(screen.getByText('Changed by you')).toBeInTheDocument();
		expect(screen.queryByRole('button', { name: "Reset to the session's rule" })).toBeNull();
	});
});

describe('TitleGroupTable with caller rows', () => {
	function showRows(key: GroupKey, canEdit = true) {
		const tracks = johnWickTracks();
		const group = groupTitles(tracks).find((g) => g.key === key)!;
		renderComponent(TitleGroupTableHarness, { props: { group, job, tracks, canEdit, isTv: false } });
		return group;
	}

	it('renders caller rows and puts the select-all in the caller header', async () => {
		Element.prototype.scrollIntoView = vi.fn();
		const group = showRows('feature');
		const rows = screen.getAllByTestId('caller-row');
		expect(rows.map((r) => r.firstElementChild?.textContent)).toEqual(group.kept.map((t) => String(t.index)));
		expect(
			within(screen.getByTestId('caller-rip-header')).getByRole('checkbox', { name: 'Rip every title in Feature' })
		).toBeInTheDocument();
		expect(screen.queryByRole('columnheader', { name: 'Source' })).toBeNull();
		expect(screen.queryByRole('checkbox', { name: /Include track/ })).toBeNull();
		expect(screen.queryByTitle('Search title')).toBeNull();
		// The family fold-outs keep their lines; an open one lists the caller's rows.
		await fireEvent.click(toggleOf('left-out'));
		expect(within(familyOf('left-out')).getAllByTestId('caller-member').length).toBeGreaterThan(0);
	});

	it("hands each row its reason and a Choose another that opens the row's family", async () => {
		Element.prototype.scrollIntoView = vi.fn();
		showRows('feature');
		const film = screen.getAllByTestId('caller-row')[0];
		expect(film).toHaveTextContent('Kept out of 299 playlists with the same clips, because MakeMKV lists it first.');
		expect(toggleOf('left-out')).toHaveAttribute('aria-expanded', 'false');
		await fireEvent.click(within(film).getByRole('button', { name: 'Pick another' }));
		expect(toggleOf('left-out')).toHaveAttribute('aria-expanded', 'true');
		await waitFor(() => expect(Element.prototype.scrollIntoView).toHaveBeenCalled());
	});

	it('leaves the select-all out of the caller header for a guest', () => {
		showRows('extras', false);
		expect(within(screen.getByTestId('caller-rip-header')).queryByRole('checkbox')).toBeNull();
	});
});

describe('TitleFamilyLine', () => {
	const skippedFamily = () => {
		const tracks = johnWickTracks();
		const feature = groupTitles(tracks).find((g) => g.key === 'feature')!;
		return { tracks, family: feature.families.find((f) => f.kind === 'left-out')! };
	};

	it('renders caller member rows when open', async () => {
		const { tracks, family } = skippedFamily();
		renderComponent(TitleFamilyLineHarness, { props: { family, job, tracks, canEdit: true } });
		expect(screen.queryByTestId('caller-member')).toBeNull();
		await fireEvent.click(screen.getAllByRole('button')[0]);
		expect(screen.getAllByTestId('caller-member')).toHaveLength(5);
		expect(screen.queryByRole('columnheader', { name: 'Playlist' })).toBeNull();
		expect(screen.getAllByRole('button', { name: 'Use as the film' })).toHaveLength(5);
	});

	it('hides Use as the film when canChoose is false', async () => {
		const { tracks, family } = skippedFamily();
		renderComponent(TitleFamilyLine, { props: { family, job, tracks, canEdit: true, canChoose: false } });
		await fireEvent.click(screen.getAllByRole('button')[0]);
		expect(screen.getAllByRole('row').length).toBeGreaterThan(1);
		expect(screen.queryByRole('button', { name: 'Use as the film' })).toBeNull();
		cleanup();
		renderComponent(TitleFamilyLineHarness, { props: { family, job, tracks, canEdit: true, canChoose: false } });
		await fireEvent.click(screen.getAllByRole('button')[0]);
		expect(screen.getAllByTestId('caller-member')).toHaveLength(5);
		expect(screen.queryByRole('button', { name: 'Use as the film' })).toBeNull();
	});
});

describe('TitleGroupTable, the title search', () => {
	const candidate: ProviderRecordView = {
		title: 'Picked',
		year: 2021,
		kind: 'movie',
		poster_url: null,
		provider_id: 'tt1'
	};
	// The film carries a title, so its search panel offers Clear Override.
	const named = () => johnWickTracks().map((t) => (t.index === 1 ? { ...t, title: 'John Wick', year: 2014 } : t));
	const panel = () => screen.queryByRole('radiogroup', { name: 'Title source' });

	it('opens from the row, applies a match, and the apply closes the panel and refreshes', async () => {
		vi.mocked(searchMetadata).mockResolvedValue({ candidates: [candidate] } as never);
		const onrefresh = show('feature', named());
		const button = within(rowOf(1)).getByRole('button', { name: 'Search title' });
		await fireEvent.click(button);
		expect(panel()).toBeInTheDocument();
		expect(button).toHaveAttribute('aria-pressed', 'true');
		await fireEvent.input(screen.getByRole('textbox', { name: 'Title' }), { target: { value: 'wick' } });
		await fireEvent.click(screen.getByText('Search'));
		await fireEvent.click(await screen.findByRole('button', { name: 'Use this match' }));
		await waitFor(() => expect(panel()).toBeNull());
		expect(updateTrack).toHaveBeenCalledWith('job_john_wick', 'trk_1', expect.objectContaining({ title: 'Picked' }));
		expect(onrefresh).toHaveBeenCalledTimes(1);
	});

	it('closes from the panel, and Clear Override refreshes and leaves it open', async () => {
		vi.mocked(clearTrackTitle).mockResolvedValue(undefined as never);
		const onrefresh = show('feature', named());
		await fireEvent.click(within(rowOf(1)).getByRole('button', { name: 'Search title' }));
		await fireEvent.click(screen.getByText('Clear Override'));
		await waitFor(() => expect(onrefresh).toHaveBeenCalledTimes(1));
		expect(clearTrackTitle).toHaveBeenCalledWith('job_john_wick', 'trk_1');
		expect(panel()).toBeInTheDocument();
		await fireEvent.click(screen.getByRole('button', { name: 'Close' }));
		expect(panel()).toBeNull();
		expect(within(rowOf(1)).getByRole('button', { name: 'Search title' })).toHaveAttribute('aria-pressed', 'false');
	});
});

describe('TitleGroupTable, rows', () => {
	it('shows a failed tick and does not refresh', async () => {
		vi.mocked(updateTrack).mockRejectedValueOnce(new Error('offline'));
		const onrefresh = show('extras');
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Include track 132' }));
		expect(await screen.findByText('Failed to update track: offline')).toHaveClass('field-error');
		expect(onrefresh).not.toHaveBeenCalled();
	});

	it("names a title without a name of its own after the job, with the job's year when it has one", () => {
		const nameless = johnWickTracks().map((t) => (t.index === 132 ? { ...t, playlist_name: null } : t));
		show('extras', nameless);
		expect(rowOf(132)).toHaveTextContent('John Wick (2014)');
		cleanup();
		show('extras', nameless, true, createJob({ ...job, year: null }));
		expect(rowOf(132)).toHaveTextContent('John Wick');
		expect(rowOf(132)).not.toHaveTextContent('(2014)');
		cleanup();
		show('extras', nameless, true, createJob({ ...job, title: null, year: null }));
		expect(rowOf(132)).toHaveTextContent('Untitled');
	});

	it('shows a reader the category as text, nothing for a title without one, and Excluded for an unticked row', () => {
		const tracks = johnWickTracks().map((t) => {
			if (t.index === 215) return { ...t, category: null };
			return t.index === 216 ? { ...t, excluded: true } : t;
		});
		show('extras', tracks, false);
		expect(within(rowOf(132)).getAllByRole('cell')[3]).toHaveTextContent('Extra');
		expect(within(rowOf(215)).getAllByRole('cell')[3]).toHaveTextContent('');
		expect(rowOf(216)).toHaveTextContent('Excluded');
		expect(rowOf(132)).toHaveTextContent('Included');
	});

	it('shows a reader no category on a copy that stands as a row: its class label says what it is', () => {
		const tracks = johnWickTracks().map((t) =>
			t.index === 132 ? { ...t, title_class: 'duplicate' as const, title_class_ref: 'gone.mpls' } : t
		);
		show('extras', tracks, false);
		expect(within(rowOf(132)).getAllByRole('cell')[2]).toHaveTextContent('');
		expect(within(rowOf(132)).getByTestId('track-class-label')).toBeInTheDocument();
	});

	it('select-all reads a title with no tick recorded as ticked', async () => {
		const tracks = johnWickTracks().map((t) => (t.index === 132 ? { ...t, excluded: undefined } : t));
		show('extras', tracks);
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Rip every title in Extras' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalled());
		const edits = vi.mocked(patchJob).mock.calls[0][1].tracks ?? [];
		// Every extra is ticked (the one with no tick recorded included), so the click unticks them all.
		expect(edits.every((e) => e.excluded === true)).toBe(true);
		expect(edits.map((e) => e.track_id)).toContain('trk_132');
	});
});
