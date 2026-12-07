// Open arm the coverage tool reports that is Svelte's, not the component's:
// `data-testid="concurrency-lane-{lane}"` (29:4) compiles to `(...) ?? ''`,
// and `lane` is a required key of LANE_COLORS, so it is always a string.
import { describe, it, expect, afterEach } from 'vitest';
import { createRawSnippet } from 'svelte';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import ConcurrencyLane, { laneTitleId } from '../ConcurrencyLane.svelte';

const snippet = (html: string) => createRawSnippet(() => ({ render: () => html }));

afterEach(() => cleanup());

describe('ConcurrencyLane', () => {
	it('names its title by the lane, so the limit can point at it', () => {
		renderComponent(ConcurrencyLane, { lane: 'cpu', title: 'CPU video encodes' });
		const title = screen.getByRole('heading', { name: 'CPU video encodes' });
		expect(title).toHaveAttribute('id', laneTitleId('cpu'));
		expect(laneTitleId('cpu')).toBe('concurrency-lane-title-cpu');
	});

	it('paints its accent in the lane colour', () => {
		renderComponent(ConcurrencyLane, { lane: 'audio', title: 'Audio encodes' });
		expect(screen.getByTestId('concurrency-lane-audio').style.getPropertyValue('--lane-color')).toBe(
			'var(--color-accent-1)'
		);
	});

	it('shows only the title when given no help, limit or body', () => {
		const { container } = renderComponent(ConcurrencyLane, { lane: 'gpu', title: 'GPU video encodes' });
		expect(container.querySelector('.concurrency-lane-control')).toBeNull();
		expect(container.querySelector('.concurrency-lane-body')).toBeNull();
	});

	it('renders its help, its limit with the caption, and its body', () => {
		renderComponent(ConcurrencyLane, {
			lane: 'cpu',
			title: 'CPU video encodes',
			limitLabel: 'Encodes at once',
			help: snippet('<p>help text</p>'),
			control: snippet('<input aria-label="limit" />'),
			children: snippet('<div>card list</div>')
		});
		expect(screen.getByText('help text')).toBeInTheDocument();
		expect(screen.getByText('Encodes at once')).toBeInTheDocument();
		expect(screen.getByLabelText('limit')).toBeInTheDocument();
		expect(screen.getByText('card list')).toBeInTheDocument();
	});

	it('leaves the caption out when the limit has none', () => {
		const { container } = renderComponent(ConcurrencyLane, {
			lane: 'cpu',
			title: 'CPU video encodes',
			control: snippet('<input aria-label="limit" />')
		});
		expect(screen.getByLabelText('limit')).toBeInTheDocument();
		expect(container.querySelector('.concurrency-lane-limit-label')).toBeNull();
	});
});
