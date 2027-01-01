import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup } from '$lib/testing/render';
import type { ProviderRecordView } from '$lib/types/api.gen';
import { TitleEditDraft } from '$lib/stores/title-edit-draft.svelte';
import EditBeforeUsing from '../EditBeforeUsing.svelte';

afterEach(cleanup);

const candidate: ProviderRecordView = {
	title: 'Alien',
	year: 1979,
	kind: 'movie',
	poster_url: null,
	provider_id: 'tt1'
};
const toggle = () => fireEvent.click(screen.getByRole('button', { name: 'Edit before using' }));

describe('EditBeforeUsing', () => {
	it('opens the fields on the match, and tells the caller only when the toggle closes them', async () => {
		const onclose = vi.fn();
		renderComponent(EditBeforeUsing, { props: { draft: new TitleEditDraft(), candidate, onclose } });
		expect(screen.queryByLabelText('Title')).toBeNull();
		await toggle();
		expect(screen.getByLabelText('Title')).toHaveValue('Alien');
		expect(onclose).not.toHaveBeenCalled();
		await toggle();
		expect(screen.queryByLabelText('Title')).toBeNull();
		expect(onclose).toHaveBeenCalledOnce();
	});

	it('closes without a caller to tell', async () => {
		renderComponent(EditBeforeUsing, { props: { draft: new TitleEditDraft(), candidate } });
		await toggle();
		await toggle();
		expect(screen.getByRole('button', { name: 'Edit before using' })).toHaveAttribute('aria-expanded', 'false');
	});
});
