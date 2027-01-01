import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup } from '$lib/testing/render';
import DiscReviewStatusBar from '../DiscReviewStatusBar.svelte';

const START = '2025-06-15T12:00:00Z';

function baseProps(overrides: Record<string, unknown> = {}) {
	return {
		label: 'Waiting for review',
		icon: 'clock',
		waitStartTime: START,
		waitSeconds: 120,
		paused: false,
		held: null,
		...overrides
	};
}

describe('DiscReviewStatusBar', () => {
	beforeEach(() => {
		vi.useFakeTimers();
		vi.setSystemTime(new Date('2025-06-15T12:00:00Z'));
	});

	afterEach(() => {
		cleanup();
		vi.useRealTimers();
	});

	it('draws the state icon at 20px before the label, and no dot', () => {
		const { container } = renderComponent(DiscReviewStatusBar, { props: baseProps() });
		const icon = container.querySelector('svg');
		expect(icon).toHaveAttribute('data-icon', 'clock');
		expect(icon).toHaveClass('h-5', 'w-5');
		expect(icon).not.toHaveClass('spin');
		expect(icon?.nextElementSibling).toHaveTextContent('Waiting for review');
		expect(container.querySelector('.disc-review-widget-status-dot')).toBeNull();
	});

	it('spins only the loader', () => {
		const { container } = renderComponent(DiscReviewStatusBar, {
			props: baseProps({ label: 'Reading titles with MakeMKV...', icon: 'loader' })
		});
		expect(container.querySelector('svg[data-icon="loader"]')).toHaveClass('spin');
	});

	it('shows the label text', () => {
		renderComponent(DiscReviewStatusBar, { props: baseProps({ label: 'Ready to rip' }) });
		expect(screen.getByText('Ready to rip')).toBeInTheDocument();
	});

	it('shows no countdown when waitStartTime is null', () => {
		renderComponent(DiscReviewStatusBar, { props: baseProps({ waitStartTime: null }) });
		expect(screen.queryByText('2m 00s')).not.toBeInTheDocument();
		expect(screen.queryByRole('button')).not.toBeInTheDocument();
	});

	it('shows no countdown when waitStartTime is undefined', () => {
		renderComponent(DiscReviewStatusBar, { props: baseProps({ waitStartTime: undefined }) });
		expect(screen.queryByText('2m 00s')).not.toBeInTheDocument();
		expect(screen.queryByRole('button')).not.toBeInTheDocument();
	});

	it('shows the countdown when waitStartTime is set', () => {
		renderComponent(DiscReviewStatusBar, { props: baseProps() });
		expect(screen.getByText('2m 00s')).toBeInTheDocument();
	});

	it('shows the countdown as paused when paused', () => {
		renderComponent(DiscReviewStatusBar, { props: baseProps({ paused: true }) });
		expect(screen.getByText('Paused')).toBeInTheDocument();
	});

	it('shows the hold reason and no control when held', () => {
		renderComponent(DiscReviewStatusBar, { props: baseProps({ held: 'Drive busy' }) });
		expect(screen.getByText('Drive busy')).toBeInTheDocument();
		expect(screen.queryByRole('button')).not.toBeInTheDocument();
	});

	it('calls onpause when the pause control is pressed', async () => {
		const onpause = vi.fn();
		const onresume = vi.fn();
		renderComponent(DiscReviewStatusBar, { props: baseProps({ onpause, onresume }) });
		await fireEvent.click(screen.getByRole('button', { name: 'Pause timer' }));
		expect(onpause).toHaveBeenCalledOnce();
		expect(onresume).not.toHaveBeenCalled();
	});

	it('calls onresume when the resume control is pressed', async () => {
		const onpause = vi.fn();
		const onresume = vi.fn();
		renderComponent(DiscReviewStatusBar, { props: baseProps({ paused: true, onpause, onresume }) });
		await fireEvent.click(screen.getByRole('button', { name: 'Resume timer' }));
		expect(onresume).toHaveBeenCalledOnce();
		expect(onpause).not.toHaveBeenCalled();
	});

	it('shows no control without handlers', () => {
		renderComponent(DiscReviewStatusBar, { props: baseProps() });
		expect(screen.queryByRole('button')).not.toBeInTheDocument();
		cleanup();
		renderComponent(DiscReviewStatusBar, { props: baseProps({ paused: true }) });
		expect(screen.queryByRole('button')).not.toBeInTheDocument();
		expect(screen.getByText('Paused')).toBeInTheDocument();
	});

	it('disables the control while a toggle is in flight', () => {
		renderComponent(DiscReviewStatusBar, { props: baseProps({ onpause: vi.fn(), busy: true }) });
		expect(screen.getByRole('button', { name: 'Pause timer' })).toBeDisabled();
	});
});
