import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup } from '$lib/testing/render';
import EpisodeNumberField from '../EpisodeNumberField.svelte';

afterEach(cleanup);

function render(number: number | null = 1) {
	const onchange = vi.fn();
	const oninput = vi.fn();
	renderComponent(EpisodeNumberField, { props: { number, name: 'Pilot', label: 'Episode number', onchange, oninput } });
	return { input: screen.getByRole('textbox', { name: 'Episode number' }), onchange, oninput };
}

describe('EpisodeNumberField', () => {
	it('commits a whole number, and null for a cleared field', async () => {
		const { input, onchange } = render();
		await fireEvent.change(input, { target: { value: ' 4 ' } });
		expect(onchange).toHaveBeenLastCalledWith(4);
		await fireEvent.change(input, { target: { value: '' } });
		expect(onchange).toHaveBeenLastCalledWith(null);
		expect(screen.queryByRole('alert')).toBeNull();
	});

	it('keeps text that is not a whole number in the field, unsaved, and says so', async () => {
		const { input, onchange } = render();
		await fireEvent.change(input, { target: { value: '3-4' } });
		expect(onchange).not.toHaveBeenCalled();
		expect(screen.getByRole('alert')).toHaveTextContent('Enter a whole number, or clear the field');
		expect(input).toHaveValue('3-4');
	});

	it('drops the message once the field is edited again, and tells the caller', async () => {
		const { input, oninput } = render();
		await fireEvent.change(input, { target: { value: 'abc' } });
		expect(screen.getByRole('alert')).toBeInTheDocument();
		await fireEvent.input(input, { target: { value: '3' } });
		expect(screen.queryByRole('alert')).toBeNull();
		expect(oninput).toHaveBeenCalledTimes(1);
	});

	it('shows the episode name beside a set number only', () => {
		render(2);
		expect(screen.getByTestId('track-episode-name')).toHaveTextContent('Pilot');
		cleanup();
		render(null);
		expect(screen.queryByTestId('track-episode-name')).toBeNull();
	});
});
