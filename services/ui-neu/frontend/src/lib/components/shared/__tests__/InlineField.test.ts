import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup } from '$lib/testing/render';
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
