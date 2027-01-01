// The branch left uncovered in SourceSwitcher.svelte is a `?? ''` arm Svelte compiles around a template
// interpolation; it cannot run, since the interpolated value is a string.
import { describe, it, expect, afterEach, vi } from 'vitest';
import { createRawSnippet } from 'svelte';
import { renderComponent, screen, cleanup, fireEvent, within } from '$lib/testing/render';
import SourceSwitcher from '../SourceSwitcher.svelte';
import type { SwitcherSource } from '../../../episodes/switcher';

afterEach(cleanup);

const source = (o: Partial<SwitcherSource>): SwitcherSource => ({
	provider: 'tmdb',
	sourceId: 'placement:episode_runtime:tmdb',
	label: 'TMDb',
	rank: 2,
	discMap: false,
	state: null,
	result: '6 of 7, 0.90',
	text: 'rank 2, 6 of 7, 0.90',
	previewable: true,
	...o
});

const SOURCES: SwitcherSource[] = [
	source({
		provider: 'thediscdb',
		sourceId: 'placement:disc_map',
		label: 'TheDiscDB',
		rank: 1,
		discMap: true,
		state: 'applied',
		result: '6 of 6 exact',
		text: 'Applied, rank 1, 6 of 6 exact'
	}),
	source({ state: 'previewing', text: 'Previewing, rank 2, 5 of 6, 0.90' }),
	source({
		provider: 'tvdb',
		label: 'TVDB',
		rank: 4,
		result: 'Not set up',
		text: 'rank 4, Not set up',
		previewable: false
	})
];

function render(o: Record<string, unknown> = {}) {
	const props = {
		sources: SOURCES,
		interactive: true,
		busy: false,
		bar: null,
		onpick: vi.fn(),
		ondiscard: vi.fn(),
		onapply: vi.fn(),
		...o
	};
	renderComponent(SourceSwitcher, props);
	return props;
}

const buttons = () => within(screen.getByRole('group', { name: 'Episode sources' })).getAllByRole('button');

describe('SourceSwitcher', () => {
	it('shows one button per source with its label and its state, rank and result', () => {
		render();
		expect(buttons().map((b) => b.textContent?.replace(/\s+/g, ' ').trim())).toEqual([
			'TheDiscDB Applied, rank 1, 6 of 6 exact',
			'TMDb Previewing, rank 2, 5 of 6, 0.90',
			'TVDB rank 4, Not set up'
		]);
		expect(screen.getByText('Sources, pick one to preview it')).toBeInTheDocument();
		expect(screen.getByRole('link', { name: 'Set up sources' })).toHaveAttribute(
			'href',
			'/settings#Identification/episode_sources'
		);
	});

	it('presses the previewed source only', () => {
		render();
		expect(buttons().map((b) => b.getAttribute('aria-pressed'))).toEqual(['false', 'true', 'false']);
	});

	it('previews a source on click, and offers none that cannot be previewed', async () => {
		const props = render();
		await fireEvent.click(buttons()[0]);
		expect(props.onpick).toHaveBeenCalledWith(SOURCES[0]);
		expect(buttons()[2]).toBeDisabled();
	});

	it('waits for a running preview', () => {
		render({ busy: true });
		for (const b of buttons()) expect(b).toBeDisabled();
	});

	it('is read-only for a guest: every source shown, none clickable, no set-up link', () => {
		render({ interactive: false });
		expect(buttons()).toHaveLength(3);
		for (const b of buttons()) expect(b).toBeDisabled();
		expect(screen.getByText('Sources')).toBeInTheDocument();
		expect(screen.queryByText(/pick one to preview it/)).toBeNull();
		expect(screen.queryByRole('link', { name: 'Set up sources' })).toBeNull();
	});

	it('shows no bar without a preview', () => {
		render();
		expect(screen.queryByRole('status')).toBeNull();
		expect(screen.queryByRole('button', { name: /Pin and apply/ })).toBeNull();
	});

	it('the bar says what changes, that nothing is saved, and what pinning does', () => {
		render({ bar: { changed: 2, kept: 0, label: 'TMDb', current: 'TheDiscDB' } });
		const bar = screen.getByRole('status');
		expect(bar).toHaveTextContent('2 tracks change if you apply TMDb. Nothing is saved yet.');
		expect(bar).toHaveTextContent(
			'Applying pins TMDb for this job: it outranks TheDiscDB and your settings order here.'
		);
		expect(bar).not.toHaveTextContent('set by hand');
	});

	it('the bar counts the hand-set tracks it keeps', () => {
		render({ bar: { changed: 3, kept: 1, label: 'TVmaze', current: null } });
		expect(screen.getByRole('status')).toHaveTextContent(
			'3 tracks change if you apply TVmaze. 1 track you set by hand is kept. Nothing is saved yet.'
		);
		expect(screen.getByRole('status')).toHaveTextContent(
			'Applying pins TVmaze for this job: it outranks your settings order here.'
		);
	});

	it('Discard and Pin and apply call back', async () => {
		const props = render({ bar: { changed: 1, kept: 0, label: 'TMDb', current: 'TheDiscDB' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
		expect(props.ondiscard).toHaveBeenCalledTimes(1);
		await fireEvent.click(screen.getByRole('button', { name: 'Pin and apply TMDb' }));
		expect(props.onapply).toHaveBeenCalledTimes(1);
	});

	it('disables Discard and Pin and apply while a run is busy', () => {
		render({ busy: true, bar: { changed: 1, kept: 0, label: 'TMDb', current: null } });
		expect(screen.getByRole('button', { name: 'Discard' })).toBeDisabled();
		expect(screen.getByRole('button', { name: 'Pin and apply TMDb' })).toBeDisabled();
	});

	it('renders the options between the sources and the bar', () => {
		render({
			bar: { changed: 1, kept: 0, label: 'TMDb', current: null },
			options: createRawSnippet(() => ({ render: () => '<p>the options</p>' }))
		});
		const options = screen.getByText('the options');
		const group = screen.getByRole('group', { name: 'Episode sources' });
		expect(group.compareDocumentPosition(options) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
		expect(options.compareDocumentPosition(screen.getByRole('status')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
	});
});
