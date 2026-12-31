import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import DiscTypeIcon from '../DiscTypeIcon.svelte';

describe('DiscTypeIcon', () => {
	afterEach(() => cleanup());

	it.each([
		['dvd', 'DVD', 'disc-dvd'],
		['bluray', 'Blu-ray', 'disc-bd'],
		['bluray4k', '4K UHD', 'disc-uhd'],
		['music', 'CD', 'disc-cd'],
		['data', 'Data', 'disc-data'],
		['laserdisc', 'Unknown', 'disc-unknown']
	])('standing alone, renders %s as the lettered %s disc, named "%s"', (disctype, label, icon) => {
		renderComponent(DiscTypeIcon, { props: { disctype } });
		const svg = screen.getByRole('img', { name: label });
		expect(svg).toHaveAttribute('data-icon', icon);
	});

	it('is decorative, drawing the plain disc with no name of its own, beside its written label', () => {
		const { container } = renderComponent(DiscTypeIcon, { props: { disctype: 'bluray', decorative: true } });
		const svg = container.querySelector('svg');
		expect(svg).toHaveAttribute('data-icon', 'disc');
		expect(svg).toHaveAttribute('aria-hidden', 'true');
		expect(svg).not.toHaveAttribute('aria-label');
		expect(svg).not.toHaveAttribute('title');
	});

	it.each([null, undefined])('renders a %s disctype as Unknown', (disctype) => {
		renderComponent(DiscTypeIcon, { props: { disctype } });
		expect(screen.getByRole('img', { name: 'Unknown' })).toHaveAttribute('data-icon', 'disc-unknown');
	});

	it('applies default size class', () => {
		renderComponent(DiscTypeIcon, { props: { disctype: 'dvd' } });
		expect(screen.getByRole('img', { name: 'DVD' })).toHaveClass('h-6', 'w-6', 'inline-block');
	});

	it('applies custom size class', () => {
		renderComponent(DiscTypeIcon, { props: { disctype: 'dvd', size: 'h-4 w-4' } });
		expect(screen.getByRole('img', { name: 'DVD' })).toHaveClass('h-4', 'w-4');
	});
});
