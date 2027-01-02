import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup } from '$lib/testing/render';
import ChannelRow from '../ChannelRow.svelte';
import type { Channel } from '$lib/types/notifications';

const ch: Channel = {
	id: 1,
	type: 'apprise',
	name: 'Discord',
	enabled: true,
	config: { type: 'apprise', url: 'discord://a/b' },
	subscribed_events: ['job.started', 'job.failed'],
	templates: {},
	last_fired_at: new Date(Date.now() - 10 * 60000).toISOString(),
	last_success_at: null,
	last_error: null
};

describe('ChannelRow', () => {
	afterEach(() => cleanup());

	it('shows name, event count, and last-fired time', () => {
		renderComponent(ChannelRow, { props: { channel: ch, serviceName: 'Discord' } });
		expect(screen.getByText('Discord')).toBeInTheDocument();
		expect(screen.getByText(/2 events/)).toBeInTheDocument();
		expect(screen.getByText(/10m ago/)).toBeInTheDocument();
	});

	it('shows the error in the secondary line when present', () => {
		renderComponent(ChannelRow, { props: { channel: { ...ch, last_error: 'HTTP 502' }, serviceName: 'Discord' } });
		expect(screen.getByText(/HTTP 502/)).toBeInTheDocument();
	});

	it('Enter on the row itself expands it', async () => {
		const onexpand = vi.fn();
		const { container } = renderComponent(ChannelRow, { props: { channel: ch, serviceName: 'Discord', onexpand } });
		await fireEvent.keyDown(container.querySelector('.list-row') as HTMLElement, { key: 'Enter' });
		expect(onexpand).toHaveBeenCalledTimes(1);
	});

	it('another key on the row does not expand it', async () => {
		const onexpand = vi.fn();
		const { container } = renderComponent(ChannelRow, { props: { channel: ch, serviceName: 'Discord', onexpand } });
		await fireEvent.keyDown(container.querySelector('.list-row') as HTMLElement, { key: ' ' });
		expect(onexpand).not.toHaveBeenCalled();
	});

	it.each(['Send test', 'Edit', 'Expand'])('Enter on the %s button does not toggle the row', async (name) => {
		const onexpand = vi.fn();
		renderComponent(ChannelRow, { props: { channel: ch, serviceName: 'Discord', onexpand } });
		await fireEvent.keyDown(screen.getByRole('button', { name }), { key: 'Enter' });
		expect(onexpand).not.toHaveBeenCalled();
	});

	it('draws the send and pencil icons on the Send test and Edit buttons', () => {
		renderComponent(ChannelRow, { props: { channel: ch, serviceName: 'Discord' } });
		const send = screen.getByRole('button', { name: 'Send test' }).querySelector('svg');
		const edit = screen.getByRole('button', { name: 'Edit' }).querySelector('svg');
		expect(send).toHaveAttribute('data-icon', 'send');
		expect(send).toHaveClass('h-3.5', 'w-3.5');
		expect(edit).toHaveAttribute('data-icon', 'pencil');
		expect(edit).toHaveClass('h-3.5', 'w-3.5');
	});

	it('toggle click fires ontoggle but not onexpand', async () => {
		const ontoggle = vi.fn();
		const onexpand = vi.fn();
		renderComponent(ChannelRow, { props: { channel: ch, serviceName: 'Discord', ontoggle, onexpand } });
		await fireEvent.click(screen.getByRole('switch', { name: /enabled/i }));
		expect(ontoggle).toHaveBeenCalled();
		expect(onexpand).not.toHaveBeenCalled();
	});

	it('has an Edit button that calls onedit and shows the script for bash rows', async () => {
		const onedit = vi.fn();
		const bashChannel: Channel = {
			...ch,
			type: 'bash',
			config: { type: 'bash', script: 'plex.sh' }
		};
		renderComponent(ChannelRow, { props: { channel: bashChannel, serviceName: 'bash', onedit } });
		await fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
		expect(onedit).toHaveBeenCalled();
		expect(screen.getByText(/plex\.sh/)).toBeInTheDocument();
	});

	it('Edit click fires onedit but not onexpand', async () => {
		const onedit = vi.fn();
		const onexpand = vi.fn();
		renderComponent(ChannelRow, { props: { channel: ch, serviceName: 'Discord', onedit, onexpand } });
		await fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
		expect(onedit).toHaveBeenCalled();
		expect(onexpand).not.toHaveBeenCalled();
	});
});
