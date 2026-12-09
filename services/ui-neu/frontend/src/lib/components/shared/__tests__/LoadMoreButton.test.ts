import { describe, it, expect, afterEach, vi } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup } from '$lib/testing/render';
import LoadMoreButton from '../LoadMoreButton.svelte';

describe('LoadMoreButton', () => {
	afterEach(() => cleanup());

	it('fires onclick when clicked', async () => {
		const onclick = vi.fn();
		renderComponent(LoadMoreButton, { props: { loading: false, onclick } });
		await fireEvent.click(screen.getByRole('button', { name: 'Load more' }));
		expect(onclick).toHaveBeenCalledOnce();
	});

	it('is disabled and says so while the next page loads', () => {
		renderComponent(LoadMoreButton, { props: { loading: true, onclick: () => {} } });
		expect(screen.getByRole('button', { name: 'Loading...' })).toBeDisabled();
	});

	it('says its label when given one', () => {
		renderComponent(LoadMoreButton, { props: { loading: false, onclick: () => {}, label: 'Show all 12' } });
		expect(screen.getByRole('button', { name: 'Show all 12' })).toBeInTheDocument();
	});
});
