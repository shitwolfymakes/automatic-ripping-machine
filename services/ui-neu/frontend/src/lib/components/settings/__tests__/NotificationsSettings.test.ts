import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent, waitFor } from '$lib/testing/render';
import NotificationsSettings from '../NotificationsSettings.svelte';
import { saveArmConfig } from '$lib/api/settings';
import type { SettingsGroup } from '$lib/types/api.gen';

// NotificationsTab fetches on mount; its calls are faked so the component
// renders without a network.
vi.mock('$lib/api/channels', () => ({
	fetchChannels: vi.fn(() => Promise.resolve([])),
	fetchServices: vi.fn(() => Promise.resolve({ featured: [], services: [] })),
	fetchEventTypes: vi.fn(() => Promise.resolve([])),
	fetchDispatches: vi.fn(() => Promise.resolve([])),
	createChannel: vi.fn(),
	updateChannel: vi.fn(),
	deleteChannel: vi.fn(),
	testSendChannel: vi.fn(),
	composeUrl: vi.fn(),
	testConfig: vi.fn()
}));

vi.mock('$lib/api/settings', () => ({
	saveArmConfig: vi.fn(() => Promise.resolve({ success: true }))
}));

afterEach(() => {
	cleanup();
	vi.clearAllMocks();
});

const notificationsGroup = {
	name: 'Notifications',
	fields: [
		{
			key: 'notifications_enabled',
			group: 'Notifications',
			tier: 'operator',
			label: 'Enable notifications',
			help: '',
			type: 'bool',
			editable: true,
			enum_values: null
		},
		{
			key: 'event_retention_days',
			group: 'Notifications',
			tier: 'operator',
			label: 'Keep event history (days)',
			help: '',
			type: 'int',
			editable: true,
			enum_values: null
		}
	]
} as unknown as SettingsGroup;

const retention = () => screen.getByRole('spinbutton', { name: /Keep event history/ });

const master = () => screen.getByRole('switch', { name: /enable notifications/i });
const disabledHint = () => screen.queryByText(/notifications are disabled/i);

describe('NotificationsSettings', () => {
	it('renders the heading, description and autosave hint', () => {
		renderComponent(NotificationsSettings, { enabled: false, ontoggle: vi.fn() });
		expect(screen.getByRole('heading', { name: 'Notifications' })).toBeInTheDocument();
		expect(screen.getByText(/manage notification channels/i)).toBeInTheDocument();
		expect(screen.getByText('(changes save automatically)')).toBeInTheDocument();
	});

	it('shows the switch off and the disabled hint without channels when disabled', () => {
		const { container } = renderComponent(NotificationsSettings, { enabled: false, ontoggle: vi.fn() });
		expect(master()).toHaveAttribute('aria-checked', 'false');
		expect(disabledHint()).toBeInTheDocument();
		expect(container.querySelector('.notifications-tab')).toBeNull();
	});

	it('shows the switch on and the channels area without the hint when enabled', () => {
		const { container } = renderComponent(NotificationsSettings, { enabled: true, ontoggle: vi.fn() });
		expect(master()).toHaveAttribute('aria-checked', 'true');
		expect(disabledHint()).toBeNull();
		expect(container.querySelector('.notifications-tab')).not.toBeNull();
	});

	it('calls ontoggle with true when the switch is turned on', async () => {
		const ontoggle = vi.fn();
		renderComponent(NotificationsSettings, { enabled: false, ontoggle });
		await fireEvent.click(master());
		expect(ontoggle).toHaveBeenCalledWith(true);
	});

	it('calls ontoggle with false when the switch is turned off', async () => {
		const ontoggle = vi.fn();
		renderComponent(NotificationsSettings, { enabled: true, ontoggle });
		await fireEvent.click(master());
		expect(ontoggle).toHaveBeenCalledWith(false);
	});

	it('labels the switch and links it to the notifications settings help', () => {
		renderComponent(NotificationsSettings, { enabled: false, ontoggle: vi.fn() });
		expect(document.querySelector('label[for="auto-save-notifications_enabled"]')).toHaveTextContent(
			'Enable notifications'
		);
		expect(master()).toHaveAttribute('id', 'auto-save-notifications_enabled');
		expect(screen.getByRole('link', { name: 'Docs for Enable notifications (opens in a new tab)' })).toHaveAttribute(
			'href',
			'/help/guide/configuring-arm#notifications'
		);
	});

	it('toggles the switch when its label is clicked', async () => {
		const ontoggle = vi.fn();
		renderComponent(NotificationsSettings, { enabled: false, ontoggle });
		await fireEvent.click(document.querySelector('label[for="auto-save-notifications_enabled"]') as HTMLElement);
		expect(ontoggle).toHaveBeenCalledExactlyOnceWith(true);
	});

	it.each([false, true])('shows event retention whatever the switch (enabled=%s)', (enabled) => {
		renderComponent(NotificationsSettings, {
			enabled,
			ontoggle: vi.fn(),
			group: notificationsGroup,
			config: { notifications_enabled: enabled, event_retention_days: 30 }
		});
		expect(screen.getByTestId('event-history')).toHaveTextContent('Event history');
		expect(retention()).toHaveValue(30);
		// The master switch is its own control, never repeated in the form.
		expect(screen.getAllByRole('switch', { name: /enable notifications/i })).toHaveLength(1);
	});

	it('saves an edited retention and reports it to onsaved', async () => {
		const onsaved = vi.fn();
		renderComponent(NotificationsSettings, {
			enabled: false,
			ontoggle: vi.fn(),
			group: notificationsGroup,
			config: { event_retention_days: 30 },
			onsaved
		});
		await fireEvent.input(retention(), { target: { value: '0' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
		await waitFor(() => expect(saveArmConfig).toHaveBeenCalledWith({ event_retention_days: 0 }));
		expect(onsaved).toHaveBeenCalledWith({ event_retention_days: 0 });
	});

	it('omits event retention until the schema group is loaded', () => {
		renderComponent(NotificationsSettings, { enabled: false, ontoggle: vi.fn() });
		expect(screen.queryByTestId('event-history')).toBeNull();
	});
});
