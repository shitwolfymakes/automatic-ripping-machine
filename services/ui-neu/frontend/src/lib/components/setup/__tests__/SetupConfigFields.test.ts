import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';

const fetchSettings = vi.fn();
vi.mock('$lib/api/settings', () => ({
	fetchSettings: () => fetchSettings(),
	saveArmConfig: vi.fn(() => Promise.resolve({}))
}));

import SetupConfigFields from '../SetupConfigFields.svelte';
import Harness from './SetupConfigFieldsHarness.svelte';

type Api = {
	save(): Promise<boolean>;
	isSet(key: string): boolean;
	current(): Record<string, unknown> | null;
	refresh(): Promise<Record<string, unknown> | null>;
};
const settings = (config: Record<string, unknown>) => ({ schema: { groups: [] }, config });

afterEach(() => {
	cleanup();
	vi.clearAllMocks();
});

describe('SetupConfigFields', () => {
	it("says Loading... until the settings arrive, then draws the step's fields in a panel", async () => {
		fetchSettings.mockResolvedValue({ schema: { groups: [] }, config: {} });
		const { container } = renderComponent(SetupConfigFields, { props: { step: 'makemkv' } });
		expect(screen.getByText('Loading...')).toBeInTheDocument();
		await vi.waitFor(() => expect(container.querySelector('.config-fields-step')).not.toBeNull());
		expect(screen.queryByText('Loading...')).toBeNull();
	});

	it('shows a danger notice with the load error in place of the fields', async () => {
		fetchSettings.mockRejectedValue(new Error('API 503'));
		renderComponent(SetupConfigFields, { props: { step: 'makemkv' } });
		const failure = await screen.findByRole('alert');
		expect(failure).toHaveTextContent('API 503');
		expect(failure).toHaveClass('alert-danger');
		expect(failure.querySelector('svg')).toHaveAttribute('data-icon', 'stop-octagon');
		expect(screen.queryByText('Loading...')).toBeNull();
	});

	it('falls back to "Could not load settings" when the rejection is not an Error', async () => {
		fetchSettings.mockRejectedValue('nope');
		renderComponent(SetupConfigFields, { props: { step: 'makemkv' } });
		expect(await screen.findByRole('alert')).toHaveTextContent('Could not load settings');
	});

	it('hands the loaded config to its children', async () => {
		fetchSettings.mockResolvedValue(settings({ makemkv_key: 'T-abc' }));
		renderComponent(Harness);
		expect(await screen.findByTestId('child')).toHaveTextContent('T-abc');
	});

	it('save, isSet and current go through the form once it has loaded', async () => {
		fetchSettings.mockResolvedValue(settings({ makemkv_key: 'T-abc' }));
		const { component } = renderComponent(Harness);
		await screen.findByTestId('child');
		const api = (component as unknown as { api(): Api }).api();
		expect(api.current()).toEqual({ makemkv_key: 'T-abc' });
		expect(api.isSet('makemkv_key')).toBe(false);
		expect(await api.save()).toBe(true);
	});

	it('save and isSet answer false while no form is on the page', async () => {
		fetchSettings.mockRejectedValue(new Error('API 503'));
		const { component } = renderComponent(Harness);
		await screen.findByRole('alert');
		const api = (component as unknown as { api(): Api }).api();
		expect(api.current()).toBeNull();
		expect(api.isSet('makemkv_key')).toBe(false);
		expect(await api.save()).toBe(false);
	});

	it('refresh re-reads the config and keeps the last copy when the read fails', async () => {
		fetchSettings.mockResolvedValue(settings({ makemkv_key: 'T-abc' }));
		const { component } = renderComponent(Harness);
		await screen.findByTestId('child');
		const api = (component as unknown as { api(): Api }).api();
		fetchSettings.mockResolvedValueOnce(settings({ makemkv_key: 'T-new' }));
		expect(await api.refresh()).toEqual({ makemkv_key: 'T-new' });
		expect(await screen.findByText('T-new')).toBeInTheDocument();
		fetchSettings.mockRejectedValueOnce(new Error('blip'));
		expect(await api.refresh()).toEqual({ makemkv_key: 'T-new' });
	});
});
