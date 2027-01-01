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

	it('warns when the disc text does not support an exact hit', () => {
		renderComponent(MatchWhy, { props: { report: { ...BLADE_RUNNER_ACCEPTED, text_disagrees: true } } });
		expect(screen.getByRole('note')).toHaveTextContent("The disc's text and runtime don't look like this title.");
	});

	it('says so when ARM picked the top of several close titles', () => {
		renderComponent(MatchWhy, { props: { report: { ...BLADE_RUNNER_ACCEPTED, auto_picked: true } } });
		expect(screen.getByRole('note')).toHaveTextContent('Several titles fit closely, so ARM applied the top one.');
	});

	it('says the operator set the title instead of explaining a match that was not applied', () => {
		renderComponent(MatchWhy, { props: { report: BLADE_RUNNER_ACCEPTED, setByHand: true } });
		expect(screen.queryByTestId('match-why')).toBeNull();
		expect(screen.getByTestId('match-why-manual')).toHaveTextContent(
			"You set this title yourself; ARM's own match is not applied."
		);
	});

	it('says nothing for a title set by hand with no report', () => {
		renderComponent(MatchWhy, { props: { report: null, setByHand: true } });
		expect(screen.queryByTestId('match-why-manual')).toBeNull();
	});

	it('has no warning when the text agrees', () => {
		renderComponent(MatchWhy, { props: { report: BLADE_RUNNER_ACCEPTED } });
		expect(screen.getByTestId('match-why')).toBeInTheDocument();
		expect(screen.queryByRole('note')).toBeNull();
	});
});
