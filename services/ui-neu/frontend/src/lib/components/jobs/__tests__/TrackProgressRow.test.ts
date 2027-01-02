import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import TrackProgressRowHarness from './TrackProgressRowHarness.svelte';
import type { LiveSample } from '$lib/live/feeds';

function sample(overrides: Partial<LiveSample> = {}): LiveSample {
	return {
		pct: null,
		etaSeconds: null,
		fps: null,
		avgFps: null,
		pass: null,
		bytesDone: null,
		bytesTotal: null,
		rateBps: null,
		trackId: null,
		...overrides
	};
}

describe('TrackProgressRow', () => {
	afterEach(cleanup);

	it('draws an icon at 14px before the label when given one', () => {
		const { container } = renderComponent(TrackProgressRowHarness, { label: 'Ripping', icon: 'rip', sample: null });
		const strong = container.querySelector('strong')!;
		const icon = strong.firstElementChild;
		expect(icon).toHaveAttribute('data-icon', 'rip');
		expect(icon).toHaveClass('h-3.5', 'w-3.5');
		expect(strong.textContent?.trim()).toBe('Ripping');
	});

	it('draws no icon without one', () => {
		const { container } = renderComponent(TrackProgressRowHarness, { label: 'Staging', sample: null });
		expect(container.querySelector('strong svg')).toBeNull();
	});

	it('renders the label and the bar at the sample percent', () => {
		const { container } = renderComponent(TrackProgressRowHarness, {
			label: 'Ripping',
			sample: sample({ pct: 42 }),
			waitingText: 'Waiting for MakeMKV'
		});
		expect(screen.getByText('Ripping')).toBeTruthy();
		expect(screen.getByText('42%')).toBeTruthy();
		expect(screen.queryByText('Waiting for MakeMKV')).toBeNull();
		expect(container.querySelector('tr > td[colspan="99"]')).not.toBeNull();
	});

	it('shows the waiting text while there is no sample', () => {
		renderComponent(TrackProgressRowHarness, {
			label: 'Ripping',
			sample: null,
			waitingText: 'Waiting for MakeMKV'
		});
		expect(screen.getByText('Waiting for MakeMKV')).toBeTruthy();
	});

	it('passes the colour variable to the bar', () => {
		const { container } = renderComponent(TrackProgressRowHarness, {
			label: 'Ripping',
			sample: sample({ pct: 10 }),
			colorVar: '--color-info'
		});
		expect(container.querySelector('[data-progress-fill]')?.outerHTML).toContain('--color-info');
	});

	it('carries the test id it is given, and none by default', () => {
		renderComponent(TrackProgressRowHarness, { label: 'Staging', sample: null, testId: 'my-row' });
		expect(screen.getByTestId('my-row').tagName).toBe('TR');
		cleanup();
		const second = renderComponent(TrackProgressRowHarness, { label: 'Staging', sample: null });
		expect(second.container.querySelector('tr')?.hasAttribute('data-testid')).toBe(false);
	});

	it('renders a body snippet in place of the progress line, with the styled label', () => {
		const { container } = renderComponent(TrackProgressRowHarness, {
			label: 'Staging:',
			sample: sample({ pct: 42 }),
			body: true
		});
		expect(screen.getByTestId('custom-body').textContent).toContain('custom text');
		expect(container.querySelector('strong')?.textContent).toBe('Staging:');
		expect(screen.queryByText('42%')).toBeNull();
		expect(container.querySelector('tr > td[colspan="99"]')).not.toBeNull();
	});
});
