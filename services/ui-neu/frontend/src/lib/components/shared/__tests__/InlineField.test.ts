import { describe, it, expect, afterEach, vi } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor } from '$lib/testing/render';
import InlineField from '../InlineField.svelte';

afterEach(cleanup);

async function openEditor(props: Record<string, unknown>) {
	renderComponent(InlineField, { label: 'Limit', value: '2', canEdit: true, onsave: () => {}, ...props });
	await fireEvent.click(screen.getByRole('button', { name: /Edit Limit/ }));
	return screen.getByLabelText('Limit');
}

describe('InlineField min', () => {
	it('passes min through to the input when given', async () => {
		const input = await openEditor({ type: 'number', min: 1 });
		expect(input).toHaveAttribute('min', '1');
	});

	it('leaves min off the input when not given', async () => {
		const input = await openEditor({ type: 'number' });
		expect(input).not.toHaveAttribute('min');
	});
});

describe('InlineField unchanged commit', () => {
	it('closes the editor without saving when Enter is pressed on the current value', async () => {
		const onsave = vi.fn();
		const input = await openEditor({ onsave });
		await fireEvent.keyDown(input, { key: 'Enter' });
		expect(onsave).not.toHaveBeenCalled();
		expect(screen.queryByLabelText('Limit')).toBeNull();
		expect(screen.getByRole('button', { name: /Edit Limit/ })).toBeInTheDocument();
	});

	it('closes the editor without saving when it loses focus on the current value', async () => {
		const onsave = vi.fn();
		const input = await openEditor({ onsave });
		await fireEvent.blur(input);
		expect(onsave).not.toHaveBeenCalled();
		expect(screen.queryByLabelText('Limit')).toBeNull();
	});
});

describe('InlineField empty and in-flight edits', () => {
	it('opens an empty editor for a null value and closes it unchanged', async () => {
		const onsave = vi.fn();
		const input = await openEditor({ value: null, onsave });
		expect(input).toHaveValue('');
		await fireEvent.keyDown(input, { key: 'Enter' });
		expect(onsave).not.toHaveBeenCalled();
		expect(screen.queryByLabelText('Limit')).toBeNull();
	});

	it('saves once when the field loses focus while the save is still running', async () => {
		let finish: () => void = () => {};
		const onsave = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)));
		const input = await openEditor({ onsave });
		await fireEvent.input(input, { target: { value: '5' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		await fireEvent.blur(input);
		expect(onsave).toHaveBeenCalledTimes(1);
		expect(onsave).toHaveBeenCalledWith('5');
		finish();
		await waitFor(() => expect(screen.queryByLabelText('Limit')).toBeNull());
	});

	it('treats a cleared number input as empty text', async () => {
		const onsave = vi.fn();
		const input = await openEditor({ type: 'number', onsave });
		await fireEvent.input(input, { target: { value: '' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		expect(onsave).toHaveBeenCalledWith('');
	});
});
