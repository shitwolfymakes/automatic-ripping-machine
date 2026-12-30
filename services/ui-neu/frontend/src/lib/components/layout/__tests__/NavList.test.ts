import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup } from '$lib/testing/render';
import NavList from '../NavList.svelte';
import type { NavItem } from '$lib/layout/nav';

const items: NavItem[] = [
	{ href: '/', label: 'Dashboard', icon: 'home' },
	{ href: '/notifications', label: 'Notifications', icon: 'bell' },
	{ href: '/logs', label: 'Logs', icon: 'logs' }
];

function render(props: Record<string, unknown> = {}) {
	return renderComponent(NavList, { props: { items, pathname: '/logs', notificationCount: null, ...props } });
}

describe('NavList', () => {
	afterEach(() => cleanup());

	it('renders one link per item with its icon and label', () => {
		const { container } = render();
		const links = screen.getAllByRole('link');
		expect(links.map((a) => a.getAttribute('href'))).toEqual(['/', '/notifications', '/logs']);
		expect(links[1]).toHaveTextContent('Notifications');
		const icons = container.querySelectorAll('nav.nav svg');
		expect(icons[2]).toHaveAttribute('data-icon', 'logs');
		expect(icons[2]).toHaveClass('h-5', 'w-5');
	});

	it('marks only the active item', () => {
		render();
		const [dash, notif, logs] = screen.getAllByRole('link');
		expect(logs).toHaveAttribute('data-active', 'true');
		expect(dash).not.toHaveAttribute('data-active');
		expect(notif).not.toHaveAttribute('data-active');
	});

	it('shows the badge on notifications when the count is positive', () => {
		const { container } = render({ notificationCount: 3 });
		const badges = container.querySelectorAll('.nav-badge');
		expect(badges).toHaveLength(1);
		expect(badges[0]).toHaveTextContent('3');
		expect(screen.getByRole('link', { name: /notifications/i })).toContainElement(badges[0] as HTMLElement);
	});

	it.each([null, 0])('hides the badge when the count is %s', (notificationCount) => {
		const { container } = render({ notificationCount });
		expect(container.querySelector('.nav-badge')).toBeNull();
	});

	it('calls onnavigate when a link is clicked', async () => {
		const onnavigate = vi.fn();
		render({ onnavigate });
		await fireEvent.click(screen.getByRole('link', { name: /logs/i }));
		expect(onnavigate).toHaveBeenCalledTimes(1);
	});

	it('clicks without a handler do nothing', async () => {
		render();
		await expect(fireEvent.click(screen.getByRole('link', { name: /logs/i }))).resolves.toBeDefined();
	});
});
