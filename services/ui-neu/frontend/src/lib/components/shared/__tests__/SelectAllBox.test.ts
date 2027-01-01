import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent, waitFor } from '$lib/testing/render';
import SelectAllBox from '../SelectAllBox.svelte';

afterEach(cleanup);

const on = { id: 'on', excluded: false };
const off = { id: 'off', excluded: true };

function box(tracks: { id: string; excluded?: boolean }[], onset = vi.fn(() => Promise.resolve(true))) {
	renderComponent(SelectAllBox, { props: { tracks, label: 'Include every title', onset } });
	return { input: screen.getByRole('checkbox', { name: 'Include every title' }) as HTMLInputElement, onset };
}

describe('SelectAllBox', () => {
	it.each([
		['every title is ticked', [on], true, false],
		['no title is ticked', [off], false, false],
		['some are ticked', [on, off], false, true]
	])('shows that %s', (_name, tracks, checked, indeterminate) => {
		const { input } = box(tracks);
		expect(input.checked).toBe(checked);
		expect(input.indeterminate).toBe(indeterminate);
	});

	it('ticks only the unticked titles', async () => {
		const { input, onset } = box([on, off]);
		await fireEvent.click(input);
		expect(onset).toHaveBeenCalledWith([{ track_id: 'off', excluded: false }]);
	});

	it('unticks every title when all are ticked', async () => {
		const { input, onset } = box([on, { id: 'unset' }]);
		await fireEvent.click(input);
		expect(onset).toHaveBeenCalledWith([
			{ track_id: 'on', excluded: true },
			{ track_id: 'unset', excluded: true }
		]);
	});

	it('is locked while saving and goes back to the saved state after a failure', async () => {
		let settle = (_saved: boolean) => {};
		const { input } = box(
			[on, off],
			vi.fn(() => new Promise<boolean>((resolve) => (settle = resolve)))
		);
		await fireEvent.click(input);
		expect(input).toBeDisabled();
		settle(false);
		await waitFor(() => expect(input).toBeEnabled());
		expect(input.checked).toBe(false);
		expect(input.indeterminate).toBe(true);
	});

	it('is absent with nothing to tick', () => {
		renderComponent(SelectAllBox, { props: { tracks: [], label: 'Include every title', onset: vi.fn() } });
		expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
	});
});
