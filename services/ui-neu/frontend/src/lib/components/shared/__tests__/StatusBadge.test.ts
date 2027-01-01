import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import StatusBadge from '../StatusBadge.svelte';

describe('StatusBadge', () => {
	afterEach(() => cleanup());

	it.each([
		['ripping', 'Ripping', 'active'],
		['COMPLETE', 'Complete', 'success'],
		['in_progress', 'In Progress', 'unknown'],
		['running', 'Running', 'unknown'],
		['done_partial', 'Done (partial)', 'error'],
		['waiting_identify', 'Waiting to identify', 'warning'],
		['awaiting_review', 'Ready: review', 'warning'],
		// Unmapped statuses humanize (proper-cased) rather than leaking raw text.
		['something_new', 'Something New', 'unknown']
	])('renders status=%s as "%s" with data-status %s', (status, expectedText, expectedDataStatus) => {
		renderComponent(StatusBadge, { props: { status } });
		const badge = screen.getByText(expectedText);
		expect(badge).toBeInTheDocument();
		expect(badge).toHaveAttribute('data-status', expectedDataStatus);
	});

	it('renders null status as Unknown', () => {
		renderComponent(StatusBadge, { props: { status: null } });
		const badge = screen.getByText('Unknown');
		expect(badge).toBeInTheDocument();
		expect(badge).toHaveAttribute('data-status', 'unknown');
	});

	it('renders Complete for a done transcode job when given the effective status', () => {
		renderComponent(StatusBadge, { props: { status: 'complete' } });
		expect(screen.getByText('Complete')).toBeInTheDocument();
	});

	it('the hero size uses the headline wording, the hero class and a spinning disc while work runs', () => {
		const { container } = renderComponent(StatusBadge, { props: { status: 'ripping', size: 'hero' } });
		const badge = screen.getByText('Ripping').closest('.badge')!;
		expect(badge).toHaveClass('badge', 'badge-status', 'badge-hero');
		expect(badge).toHaveAttribute('data-status', 'active');
		expect(container.querySelector('.badge-hero-spin')).not.toBeNull();
	});

	it('the hero size shows no spinning disc once the work is done', () => {
		const { container } = renderComponent(StatusBadge, { props: { status: 'awaiting_review', size: 'hero' } });
		expect(screen.getByText('Waiting for review')).toBeInTheDocument();
		expect(container.querySelector('.badge-hero-spin')).toBeNull();
	});

	it('the hero size reads Unknown, with no spinning disc, for a job with no status', () => {
		const { container } = renderComponent(StatusBadge, { props: { status: null, size: 'hero' } });
		expect(screen.getByText('Unknown').closest('.badge')).toHaveClass('badge-hero');
		expect(container.querySelector('.badge-hero-spin')).toBeNull();
	});

	it('the default size keeps the short label and no hero class', () => {
		renderComponent(StatusBadge, { props: { status: 'awaiting_review' } });
		expect(screen.getByText('Ready: review')).not.toHaveClass('badge-hero');
	});
});
