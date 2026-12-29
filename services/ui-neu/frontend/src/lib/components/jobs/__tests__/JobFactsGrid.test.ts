// Open arms the coverage tool reports that are Svelte's, not the component's:
// each attribute `{...}` below compiles to `(...) ?? ''`, and none can be
// nullish. The edited field in each editor cell's test id: `fact-{edit}` for a
// number fact and `fact-{textEdit}` for a CD text fact, each inside an #if on
// the same value.
import { describe, it, expect, afterEach, vi } from 'vitest';
import { renderComponent, screen, fireEvent, waitFor, within, cleanup } from '$lib/testing/render';
import JobFactsGrid from '../JobFactsGrid.svelte';
import type { MetadataField } from '$lib/jobs/fields';

afterEach(cleanup);

function render(
	fields: MetadataField[],
	canEdit = true,
	onsave = vi.fn().mockResolvedValue(undefined),
	ontextsave = vi.fn().mockResolvedValue(undefined)
) {
	renderComponent(JobFactsGrid, { groups: [{ key: 'job', fields }], canEdit, onsave, ontextsave });
	return onsave;
}

describe('JobFactsGrid', () => {
	it('renders one labelled list per column, each fact a term and its value', () => {
		const { container } = renderComponent(JobFactsGrid, {
			groups: [
				{ key: 'disc', fields: [{ label: 'Disc Type', value: 'Blu-ray' }] },
				{ key: 'job', fields: [{ label: 'Status', value: 'Ripped' }] },
				{ key: 'sources', fields: [{ label: 'Poster', value: 'Auto' }] }
			],
			canEdit: true,
			onsave: vi.fn(),
			ontextsave: vi.fn()
		});
		const lists = container.querySelectorAll('dl.fact-columns-group');
		expect(lists).toHaveLength(3);
		expect(lists[0]).toHaveAttribute('data-group', 'disc');
		expect(within(lists[1] as HTMLElement).getByText('Status').tagName).toBe('DT');
		expect(
			within(lists[1] as HTMLElement)
				.getByText('Ripped')
				.closest('dd')
		).not.toBeNull();
	});

	it('a guest sees the year as text', () => {
		render([{ label: 'Year', value: '1979', edit: 'year', raw: '1979' }], false);
		expect(screen.getByText('1979')).toBeInTheDocument();
		expect(screen.queryByRole('button')).toBeNull();
	});

	it('shows an empty value as a faint dash', () => {
		render([{ label: 'Drive', value: '-' }]);
		expect(screen.getByText('-')).toHaveClass('fact-columns-empty');
	});

	it('renders a link field as a new-tab link', () => {
		render([{ label: 'IMDb', value: 'tt0078748', link: 'https://imdb.com/title/tt0078748' }]);
		const a = screen.getByRole('link', { name: 'tt0078748' });
		expect(a).toHaveAttribute('href', 'https://imdb.com/title/tt0078748');
		expect(a).toHaveAttribute('target', '_blank');
		expect(a).not.toHaveClass('mono');
	});

	it('renders a mono link field with the mono classes', () => {
		render([{ label: 'IMDb', value: 'tt0078748', link: 'https://imdb.com/x', mono: true }]);
		const a = screen.getByRole('link', { name: 'tt0078748' });
		expect(a).toHaveClass('mono', 'job-detail-metadata-mono');
	});

	it.each(['season', 'disc_number', 'disc_total', 'year'] as const)('edits %s with a number input', async (edit) => {
		render([{ label: 'Field', value: '3', edit, raw: '3' }]);
		const cell = screen.getByTestId(`fact-${edit}`);
		await fireEvent.click(within(cell).getByRole('button'));
		expect(within(cell).getByRole('spinbutton')).toBeInTheDocument();
	});

	it('starts the editor from raw when set', async () => {
		render([{ label: 'Year', value: '1979', edit: 'year', raw: '1979' }]);
		const cell = screen.getByTestId('fact-year');
		await fireEvent.click(within(cell).getByRole('button'));
		expect(within(cell).getByRole('spinbutton')).toHaveValue(1979);
	});

	it('starts the editor empty when raw is unset', async () => {
		render([{ label: 'Year', value: '-', edit: 'year' }]);
		const cell = screen.getByTestId('fact-year');
		await fireEvent.click(within(cell).getByRole('button'));
		expect(within(cell).getByRole('spinbutton')).toHaveValue(null);
	});

	it('edits a text field and reports it to ontextsave', async () => {
		const ontextsave = vi.fn().mockResolvedValue(undefined);
		render([{ label: 'Artist', value: '-', textEdit: 'artist', raw: '' }], true, vi.fn(), ontextsave);
		const cell = screen.getByTestId('fact-artist');
		await fireEvent.click(within(cell).getByRole('button', { name: 'Edit Artist' }));
		const input = within(cell).getByRole('textbox');
		await fireEvent.input(input, { target: { value: 'Lali Puna' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		await waitFor(() => expect(ontextsave).toHaveBeenCalledWith('artist', 'Lali Puna'));
	});

	it('shows a text field without an editor when canEdit is off', () => {
		render([{ label: 'Album', value: 'Two Windows', textEdit: 'album', raw: 'Two Windows' }], false);
		expect(screen.queryByRole('button', { name: 'Edit Album' })).not.toBeInTheDocument();
		expect(within(screen.getByTestId('fact-album')).getByText('Two Windows')).toBeInTheDocument();
	});

	it('offers no editor button when canEdit is off', () => {
		render([{ label: 'Year', value: '1979', edit: 'year', raw: '1979' }], false);
		expect(within(screen.getByTestId('fact-year')).queryByRole('button')).not.toBeInTheDocument();
		expect(screen.getByText('1979')).toBeInTheDocument();
	});

	it('renders a plain field without mono styling or title', () => {
		render([{ label: 'Status', value: 'Done' }]);
		const v = screen.getByText('Done');
		expect(v).not.toHaveClass('mono');
		expect(v).not.toHaveAttribute('title');
	});

	it('renders a mono plain field with the value as its title', () => {
		render([{ label: 'Path', value: '/mnt/x', mono: true }]);
		const v = screen.getByText('/mnt/x');
		expect(v).toHaveClass('mono', 'job-detail-metadata-mono', 'truncate');
		expect(v).toHaveAttribute('title', '/mnt/x');
	});

	it('calls onsave with the field and the raw value when an edit is saved', async () => {
		const onsave = render([{ label: 'Year', value: '1979', edit: 'year', raw: '1979' }]);
		const cell = screen.getByTestId('fact-year');
		await fireEvent.click(within(cell).getByRole('button'));
		const input = within(cell).getByRole('spinbutton');
		await fireEvent.input(input, { target: { value: '1980' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		await waitFor(() => expect(onsave).toHaveBeenCalledWith('year', '1980'));
	});
});
