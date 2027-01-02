import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup } from '$lib/testing/render';
import JobRawMetadata from '../JobRawMetadata.svelte';

afterEach(cleanup);

const PAIRS: [string, unknown][] = [
	['title', 'Alien'],
	['year', 1979]
];

describe('JobRawMetadata', () => {
	it('is closed by default with no tree shown', () => {
		renderComponent(JobRawMetadata, { pairs: PAIRS });
		const toggle = screen.getByRole('button', { name: 'Raw metadata' });
		expect(toggle).toHaveAttribute('aria-expanded', 'false');
		expect(screen.queryByText('title')).not.toBeInTheDocument();
		expect(screen.queryByText('year')).not.toBeInTheDocument();
	});

	it('draws a 14px chevron before the heading', () => {
		renderComponent(JobRawMetadata, { pairs: PAIRS });
		const chevron = screen.getByRole('button', { name: 'Raw metadata' }).querySelector('svg');
		expect(chevron).toHaveAttribute('data-icon', 'chevron-right');
		expect(chevron).toHaveClass('h-3.5', 'w-3.5', 'chevron');
	});

	it('shows one tree per pair, by key name, when opened', async () => {
		renderComponent(JobRawMetadata, { pairs: PAIRS });
		const toggle = screen.getByRole('button', { name: 'Raw metadata' });
		await fireEvent.click(toggle);
		expect(toggle).toHaveAttribute('aria-expanded', 'true');
		expect(screen.getByText('title')).toBeInTheDocument();
		expect(screen.getByText('year')).toBeInTheDocument();
	});

	it('the tree sits in the shared terminal code block', async () => {
		renderComponent(JobRawMetadata, { pairs: PAIRS, open: true });
		const well = screen.getByText('title').closest('.code-block');
		expect(well).toHaveClass('code-block', 'code-block-terminal');
	});

	it('starts open when asked and still folds from its button', async () => {
		renderComponent(JobRawMetadata, { pairs: PAIRS, open: true });
		const toggle = screen.getByRole('button', { name: 'Raw metadata' });
		expect(toggle).toHaveAttribute('aria-expanded', 'true');
		expect(screen.getByText('title')).toBeInTheDocument();
		await fireEvent.click(toggle);
		expect(screen.queryByText('title')).not.toBeInTheDocument();
	});

	it('hides the trees again when closed', async () => {
		renderComponent(JobRawMetadata, { pairs: PAIRS });
		const toggle = screen.getByRole('button', { name: 'Raw metadata' });
		await fireEvent.click(toggle);
		await fireEvent.click(toggle);
		expect(toggle).toHaveAttribute('aria-expanded', 'false');
		expect(screen.queryByText('title')).not.toBeInTheDocument();
	});
});
