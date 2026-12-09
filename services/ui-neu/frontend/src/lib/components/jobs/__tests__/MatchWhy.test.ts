// Open arms the coverage tool reports that are Svelte's, not the component's:
// each part's label and points compile to `(...) ?? ''`, and both are strings.
import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import MatchWhy from '../MatchWhy.svelte';
import { BLADE_RUNNER_ACCEPTED } from '$lib/__fixtures__/identify-match';

describe('MatchWhy', () => {
	afterEach(cleanup);

	it('shows nothing without a breakdown', () => {
		renderComponent(MatchWhy, { props: { match: null } });
		expect(screen.queryByTestId('match-why')).toBeNull();
	});

	it('warns when the disc text does not support an exact hit', () => {
		renderComponent(MatchWhy, { props: { match: { ...BLADE_RUNNER_ACCEPTED, text_disagrees: true } } });
		expect(screen.getByRole('note')).toHaveTextContent("The disc's text and runtime don't look like this title.");
	});

	it('has no warning when the text agrees', () => {
		renderComponent(MatchWhy, { props: { match: BLADE_RUNNER_ACCEPTED } });
		expect(screen.getByTestId('match-why')).toBeInTheDocument();
		expect(screen.queryByRole('note')).toBeNull();
	});
});
