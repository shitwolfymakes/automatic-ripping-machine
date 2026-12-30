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

	it('the hero size uses the headline wording, the hero class and the rip icon while ripping', () => {
		const { container } = renderComponent(StatusBadge, { props: { status: 'ripping', size: 'hero' } });
		const badge = screen.getByText('Ripping').closest('.badge')!;
		expect(badge).toHaveClass('badge', 'badge-status', 'badge-hero');
		expect(badge).toHaveAttribute('data-status', 'active');
		expect(container.querySelector('svg[data-icon="rip"]')).not.toBeNull();
		expect(container.querySelector('.spin')).toBeNull();
	});

	it('the hero size shows the transcode icon while transcoding', () => {
		const { container } = renderComponent(StatusBadge, { props: { status: 'transcoding', size: 'hero' } });
		expect(container.querySelector('svg[data-icon="transcode"]')).not.toBeNull();
	});

	it.each(['created', 'preparing'])('the hero size shows a spinning loader while %s', (status) => {
		const { container } = renderComponent(StatusBadge, { props: { status, size: 'hero' } });
		expect(container.querySelector('svg[data-icon="loader"]')).toHaveClass('spin');
	});

	it("the hero size draws the status's icon at 26px once the work is done", () => {
		const { container } = renderComponent(StatusBadge, { props: { status: 'awaiting_review', size: 'hero' } });
		expect(screen.getByText('Waiting for review')).toBeInTheDocument();
		const icon = container.querySelector('svg');
		expect(icon).toHaveAttribute('data-icon', 'clock');
		expect(icon).toHaveClass('h-6.5', 'w-6.5');
		expect(icon).not.toHaveClass('spin');
	});

	it.each([
		['ripped', 'check-circle'],
		['ripped_partial', 'warning'],
		['failed', 'x-circle'],
		['abandoned', 'ban']
	])('the hero size draws %s with %s', (status, icon) => {
		const { container } = renderComponent(StatusBadge, { props: { status, size: 'hero' } });
		expect(container.querySelector('svg')).toHaveAttribute('data-icon', icon);
	});

	it('the default size draws no icon, even while ripping', () => {
		const { container } = renderComponent(StatusBadge, { props: { status: 'ripping' } });
		expect(container.querySelector('svg')).toBeNull();
	});

	it('the hero size shows no icon for a status with no icon of its own', () => {
		const { container } = renderComponent(StatusBadge, { props: { status: null, size: 'hero' } });
		expect(container.querySelector('svg')).toBeNull();
	});

	it('the default size keeps the short label and no hero class', () => {
		renderComponent(StatusBadge, { props: { status: 'awaiting_review' } });
		expect(screen.getByText('Ready: review')).not.toHaveClass('badge-hero');
	});
});
