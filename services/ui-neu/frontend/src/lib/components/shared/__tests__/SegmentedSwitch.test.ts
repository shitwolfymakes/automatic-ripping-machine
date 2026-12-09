import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup } from '$lib/testing/render';
import SegmentedSwitch from '../SegmentedSwitch.svelte';

const OPTIONS = [
	{ value: 'one', text: 'One per film' },
	{ value: 'all', text: 'Every version' }
];

function show(over: { value?: string; disabled?: boolean; caption?: string } = {}) {
	const onchange = vi.fn();
	renderComponent(SegmentedSwitch, {
		props: { label: 'Versions to rip', options: OPTIONS, value: over.value ?? 'one', onchange, ...over }
	});
	return onchange;
}

describe('SegmentedSwitch', () => {
	afterEach(() => cleanup());

	it('is a named radio group with the current option checked', () => {
		show();
		expect(screen.getByRole('radiogroup', { name: 'Versions to rip' })).toBeInTheDocument();
		expect(screen.getByRole('radio', { name: 'One per film' })).toBeChecked();
		expect(screen.getByRole('radio', { name: 'Every version' })).not.toBeChecked();
	});

	it('reports the other option, and nothing for the current one', async () => {
		const onchange = show();
		await fireEvent.click(screen.getByRole('radio', { name: 'One per film' }));
		expect(onchange).not.toHaveBeenCalled();
		await fireEvent.click(screen.getByRole('radio', { name: 'Every version' }));
		expect(onchange).toHaveBeenCalledWith('all');
	});

	it('disables every option', () => {
		show({ disabled: true });
		for (const radio of screen.getAllByRole('radio')) expect(radio).toBeDisabled();
	});

	it('shows a caption inside the frame only when given one', () => {
		show({ caption: 'Type' });
		expect(screen.getByText('Type')).toHaveAttribute('aria-hidden', 'true');
		cleanup();
		show();
		expect(screen.queryByText('Type')).toBeNull();
	});
});
