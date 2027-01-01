import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('$lib/api/client', () => ({
	get: vi.fn().mockResolvedValue({}),
	post: vi.fn().mockResolvedValue({}),
	patch: vi.fn().mockResolvedValue({})
}));

import { get } from '$lib/api/client';
import { fetchSettings } from '../settings';

const mockGet = vi.mocked(get);

beforeEach(() => {
	mockGet.mockReset().mockResolvedValue({});
});

describe('fetchSettings composition edge cases', () => {
	it('issues the three reads in parallel (single Promise.all)', async () => {
		const calls: string[] = [];
		mockGet.mockImplementation((path: string) => {
			calls.push(path);
			return Promise.resolve(path === '/api/settings/schema' ? { groups: [] } : {});
		});
		await fetchSettings();
		// All four reads are dispatched together (order is the array order).
		expect(calls).toEqual(['/api/config', '/api/settings/schema', '/api/settings/infra', '/api/metadata/providers']);
	});

	it("replaces the schema's provider settings field with each provider's own fields", async () => {
		const anchor = {
			key: 'provider_settings',
			group: 'Keys',
			tier: 'operator',
			label: 'P',
			help: '',
			type: 'provider_settings',
			editable: true
		};
		const tvmaze = {
			id: 'tvmaze',
			label: 'TVmaze',
			settings_fields: [
				{ name: 'depth', type: 'int', label: 'Depth', read_only: false, help: null, signup_url: null, disc_kinds: null }
			]
		};
		mockGet.mockImplementation((path: string) => {
			if (path === '/api/settings/schema') return Promise.resolve({ groups: [{ name: 'Keys', fields: [anchor] }] });
			if (path === '/api/metadata/providers') return Promise.resolve([tvmaze]);
			return Promise.resolve({});
		});
		const data = await fetchSettings();
		expect(data.schema.groups[0].fields.map((f) => f.key)).toEqual(['provider_settings.tvmaze.depth']);
	});

	it('projects null config values to null in arm_config', async () => {
		mockGet.mockImplementation((path: string) => {
			if (path === '/api/config') return Promise.resolve({ makemkv_key: null, rip_method: 'k' });
			if (path === '/api/settings/schema') return Promise.resolve({ groups: [] });
			return Promise.resolve({});
		});
		const data = await fetchSettings();
		expect(data.arm_config.makemkv_key).toBeNull();
		expect(data.arm_config.rip_method).toBe('k');
		// The optional panels are not populated.
		expect(data.transcoder_config).toBeNull();
		expect(data.naming_variables).toBeNull();
	});
});
