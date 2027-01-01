import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup } from '$lib/testing/render';
import EpisodeNumberField from '../EpisodeNumberField.svelte';

afterEach(cleanup);

function render(number: number | null = 1, save: () => void | Promise<void> = () => {}) {
	const onchange = vi.fn(save);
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

	it('shows the stored number again once a save settles without changing it', async () => {
		// Cleared, the title goes back to its automatic number: the same one, so the prop never changes.
		const { input } = render(3, () => Promise.resolve());
		await fireEvent.change(input, { target: { value: '' } });
		await vi.waitFor(() => expect(input).toHaveValue('3'));
	});

	it('empties the field again when the save leaves the title without a number', async () => {
		const { input } = render(null, () => Promise.resolve());
		await fireEvent.change(input, { target: { value: '5' } });
		await vi.waitFor(() => expect(input).toHaveValue(''));
	});

	it('leaves what was typed while the save was under way', async () => {
		let saved!: () => void;
		const { input, onchange } = render(3, () => new Promise<void>((r) => (saved = r)));
		await fireEvent.change(input, { target: { value: '4' } });
		expect(onchange).toHaveBeenCalledWith(4);
		await fireEvent.input(input, { target: { value: '45' } });
		saved();
		await new Promise((r) => setTimeout(r, 0));
		expect(input).toHaveValue('45');
	});

	it('shows the episode name beside a set number only', () => {
		render(2);
		expect(screen.getByTestId('track-episode-name')).toHaveTextContent('Pilot');
		cleanup();
		render(null);
		expect(screen.queryByTestId('track-episode-name')).toBeNull();
	});
});
