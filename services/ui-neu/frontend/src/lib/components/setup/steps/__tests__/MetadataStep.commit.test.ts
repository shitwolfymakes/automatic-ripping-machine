import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, cleanup } from '$lib/testing/render';
import type { SetupView } from '$lib/types/api.gen';

vi.mock('../../SetupConfigFields.svelte', async () => ({
	default: (await import('./fixtures/SetupConfigFieldsControlledStub.svelte')).default
}));

import MetadataStep from '../MetadataStep.svelte';
import { saveControl } from './fixtures/setup-config-fields-control';

const view: SetupView = {
	completed_at: null,
	progress: {},
	current_step: 'metadata',
	admin_default_password: false,
	checklist_dismissed: false
};
type Step = { commit(): Promise<string | false> };

afterEach(() => {
	cleanup();
	saveControl.result = true;
	saveControl.set = [];
});

const commit = () => (renderComponent(MetadataStep, { props: { view } }).component as unknown as Step).commit();

describe('MetadataStep commit', () => {
	it('stays on the step when the save fails', async () => {
		saveControl.result = false;
		expect(await commit()).toBe(false);
	});

	it('is done once a key that looks movies up is set', async () => {
		saveControl.set = ['provider_settings.omdb.api_key'];
		expect(await commit()).toBe('done');
	});

	it('needs attention with no movie key (a TV-only key does not count)', async () => {
		saveControl.set = ['provider_settings.tvdb.api_key'];
		expect(await commit()).toBe('attention');
	});
});
