// Open arms the coverage tool reports that are Svelte's, not the component's:
// each part's label, points and detail compile to `(...) ?? ''`, and all three
// are strings.
import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, cleanup, within } from '$lib/testing/render';
import MatchWhy from '../MatchWhy.svelte';
import { BLADE_RUNNER_ACCEPTED } from '$lib/__fixtures__/identify-report';

describe('MatchWhy', () => {
	afterEach(cleanup);

	it('shows nothing without a report', () => {
		renderComponent(MatchWhy, { props: { report: null } });
		expect(screen.queryByTestId('match-why')).toBeNull();
	});

	it('lists the explained candidate features with their points and notes', () => {
		renderComponent(MatchWhy, { props: { report: BLADE_RUNNER_ACCEPTED } });
		const parts = within(screen.getByRole('list', { name: 'Score by part' })).getAllByRole('listitem');
		expect(parts.map((li) => li.textContent?.trim())).toEqual([
			"Title 45.0, bd_title vs 'Blade Runner 2049': all words",
			'Year 13.5, year 2017 from the file name',
			'Runtime 20.0, runtime 164 vs disc 163 min',
			'Kind 7.0, single 163-min feature',
			'Agreement 6.0, found by TMDb and OMDb'
		]);
		expect(screen.getByRole('list', { name: 'Evidence used' })).toHaveTextContent('Searched for "Blade Runner 2049"');
	});

	it('ends the "Why this match" summary with a 12px chevron that turns when open', () => {
		renderComponent(MatchWhy, { props: { report: BLADE_RUNNER_ACCEPTED } });
		const summary = screen.getByTestId('match-why').querySelector('summary')!;
		expect(summary.textContent?.trim()).toBe('Why this match');
		const chevron = summary.lastElementChild;
		expect(chevron).toHaveAttribute('data-icon', 'chevron-right');
		expect(chevron).toHaveClass('h-3', 'w-3', 'chevron');
	});

	it('warns when the disc text does not support an exact hit', () => {
		renderComponent(MatchWhy, { props: { report: { ...BLADE_RUNNER_ACCEPTED, text_disagrees: true } } });
		expect(screen.getByRole('note')).toHaveTextContent("The disc's text and runtime don't look like this title.");
		expect(screen.getByRole('note')).toHaveClass('alert-warning');
		expect(screen.getByRole('note').querySelector('svg')).toHaveAttribute('data-icon', 'warning');
	});

	it('says so when ARM picked the top of several close titles', () => {
		renderComponent(MatchWhy, { props: { report: { ...BLADE_RUNNER_ACCEPTED, auto_picked: true } } });
		expect(screen.getByRole('note')).toHaveTextContent('Several titles fit closely, so ARM applied the top one.');
		expect(screen.getByRole('note').querySelector('svg')).toHaveAttribute('data-icon', 'info');
	});

	it.each([
		['a report', BLADE_RUNNER_ACCEPTED],
		['no report', null]
	])('shows nothing for a title set by hand, with %s', (_, report) => {
		const { container } = renderComponent(MatchWhy, { props: { report, setByHand: true } });
		expect(screen.queryByTestId('match-why')).toBeNull();
		expect(screen.queryByRole('note')).toBeNull();
		expect(container.textContent?.trim()).toBe('');
	});

	it('has no warning when the text agrees', () => {
		renderComponent(MatchWhy, { props: { report: BLADE_RUNNER_ACCEPTED } });
		expect(screen.getByTestId('match-why')).toBeInTheDocument();
		expect(screen.queryByRole('note')).toBeNull();
	});
});
