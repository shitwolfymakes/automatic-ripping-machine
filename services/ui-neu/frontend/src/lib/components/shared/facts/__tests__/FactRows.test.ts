import { describe, it, expect, afterEach } from 'vitest';
import { createRawSnippet } from 'svelte';
import { renderComponent, cleanup } from '$lib/testing/render';
import FactRows from '../FactRows.svelte';

afterEach(cleanup);

const children = createRawSnippet(() => ({
	render: () => '<div class="disc-review-widget-row"><dt>Match</dt><dd>x</dd></div>'
}));

describe('FactRows', () => {
	it('the review card keeps its rows by default', () => {
		const { container } = renderComponent(FactRows, { children });
		expect(container.querySelector('dl')).toHaveAttribute('data-variant', 'rows');
	});

	it('takes the lines variant', () => {
		const { container } = renderComponent(FactRows, { children, variant: 'lines' });
		expect(container.querySelector('dl')).toHaveAttribute('data-variant', 'lines');
	});
});
