import { describe, it, expect, beforeEach, vi } from 'vitest';
import { get } from 'svelte/store';

describe('config store', () => {
	beforeEach(() => {
		vi.resetModules();
		vi.restoreAllMocks();
	});

	it('defaults to transcoderEnabled=true and transcodeRuntimeEnabled=true before hydration', async () => {
		const { transcoderEnabled, transcodeRuntimeEnabled } = await import('../config');
		expect(get(transcoderEnabled)).toBe(true);
		expect(get(transcodeRuntimeEnabled)).toBe(true);
	});

	it('setTranscoderEnabled updates store', async () => {
		const { transcoderEnabled, setTranscoderEnabled } = await import('../config');
		setTranscoderEnabled(false);
		expect(get(transcoderEnabled)).toBe(false);
		setTranscoderEnabled(true);
		expect(get(transcoderEnabled)).toBe(true);
	});

	it('setTranscodeRuntimeEnabled updates store', async () => {
		const { transcodeRuntimeEnabled, setTranscodeRuntimeEnabled } = await import('../config');
		setTranscodeRuntimeEnabled(false);
		expect(get(transcodeRuntimeEnabled)).toBe(false);
		setTranscodeRuntimeEnabled(true);
		expect(get(transcodeRuntimeEnabled)).toBe(true);
	});

	it('hydrateConfig: capable=false hides regardless of enabled', async () => {
		globalThis.fetch = vi.fn().mockResolvedValueOnce({
			ok: true,
			json: async () => ({ transcode_capable: false, transcode_enabled: true })
		}) as unknown as typeof fetch;

		const { transcoderEnabled, transcodeRuntimeEnabled, hydrateConfig } = await import('../config');
		await hydrateConfig();
		expect(get(transcoderEnabled)).toBe(false);
		expect(get(transcodeRuntimeEnabled)).toBe(false);
	});

	it('hydrateConfig: capable=true + enabled=false gives transcoderEnabled true, transcodeRuntimeEnabled false', async () => {
		globalThis.fetch = vi.fn().mockResolvedValueOnce({
			ok: true,
			json: async () => ({ transcode_capable: true, transcode_enabled: false })
		}) as unknown as typeof fetch;

		const { transcoderEnabled, transcodeRuntimeEnabled, hydrateConfig } = await import('../config');
		await hydrateConfig();
		expect(get(transcoderEnabled)).toBe(true);
		expect(get(transcodeRuntimeEnabled)).toBe(false);
	});

	it('hydrateConfig: capable=true + enabled=true gives both true', async () => {
		globalThis.fetch = vi.fn().mockResolvedValueOnce({
			ok: true,
			json: async () => ({ transcode_capable: true, transcode_enabled: true })
		}) as unknown as typeof fetch;

		const { transcoderEnabled, transcodeRuntimeEnabled, hydrateConfig } = await import('../config');
		await hydrateConfig();
		expect(get(transcoderEnabled)).toBe(true);
		expect(get(transcodeRuntimeEnabled)).toBe(true);
	});

	it('hydrateConfig falls back to true for both flags on fetch failure', async () => {
		globalThis.fetch = vi.fn().mockRejectedValueOnce(new Error('network')) as unknown as typeof fetch;

		const {
			transcoderEnabled,
			transcodeRuntimeEnabled,
			hydrateConfig,
			setTranscoderEnabled,
			setTranscodeRuntimeEnabled
		} = await import('../config');
		setTranscoderEnabled(false);
		setTranscodeRuntimeEnabled(false);
		await hydrateConfig();
		expect(get(transcoderEnabled)).toBe(true);
		expect(get(transcodeRuntimeEnabled)).toBe(true);
	});
	it('hydrateConfig: keyedSources is true where the key comes back <hidden>', async () => {
		globalThis.fetch = vi.fn().mockResolvedValueOnce({
			ok: true,
			json: async () => ({
				transcode_capable: true,
				transcode_enabled: true,
				provider_settings: { tmdb: { api_key: '<hidden>' }, omdb: { api_key: null }, tvdb: { api_key: '' } }
			})
		}) as unknown as typeof fetch;

		const { keyedSources, hydrateConfig } = await import('../config');
		await hydrateConfig();
		expect(get(keyedSources)).toEqual({ tmdb: true, omdb: false, tvdb: false });
	});

	it('hydrateConfig: keyedSources fails open on fetch failure', async () => {
		globalThis.fetch = vi.fn().mockRejectedValueOnce(new Error('network')) as unknown as typeof fetch;

		const { keyedSources, hydrateConfig } = await import('../config');
		await hydrateConfig();
		// No provider named: each counts as keyed until the config says otherwise.
		expect(get(keyedSources)).toEqual({});
	});

	it('removeRawOnDelete is null before hydration and follows setRemoveRawOnDelete', async () => {
		const { removeRawOnDelete, setRemoveRawOnDelete } = await import('../config');
		expect(get(removeRawOnDelete)).toBeNull();
		setRemoveRawOnDelete(false);
		expect(get(removeRawOnDelete)).toBe(false);
		setRemoveRawOnDelete(true);
		expect(get(removeRawOnDelete)).toBe(true);
	});

	it('hydrateConfig: removeRawOnDelete takes the config value', async () => {
		globalThis.fetch = vi.fn().mockResolvedValueOnce({
			ok: true,
			json: async () => ({ transcode_capable: true, transcode_enabled: true, remove_raw_on_delete: false })
		}) as unknown as typeof fetch;

		const { removeRawOnDelete, hydrateConfig } = await import('../config');
		await hydrateConfig();
		expect(get(removeRawOnDelete)).toBe(false);
	});

	it('removeRawOnAbandon is null before hydration and follows setRemoveRawOnAbandon, null included', async () => {
		const { removeRawOnAbandon, setRemoveRawOnAbandon } = await import('../config');
		expect(get(removeRawOnAbandon)).toBeNull();
		setRemoveRawOnAbandon(false);
		expect(get(removeRawOnAbandon)).toBe(false);
		setRemoveRawOnAbandon(null);
		expect(get(removeRawOnAbandon)).toBeNull();
	});

	it('hydrateConfig: removeRawOnAbandon takes the config value', async () => {
		globalThis.fetch = vi.fn().mockResolvedValueOnce({
			ok: true,
			json: async () => ({ transcode_capable: true, transcode_enabled: true, remove_raw_on_abandon: false })
		}) as unknown as typeof fetch;

		const { removeRawOnAbandon, hydrateConfig } = await import('../config');
		await hydrateConfig();
		expect(get(removeRawOnAbandon)).toBe(false);
	});

	it('hydrateConfig: removeRawOnDelete goes back to unknown (null) on fetch failure', async () => {
		globalThis.fetch = vi.fn().mockRejectedValueOnce(new Error('network')) as unknown as typeof fetch;

		const { removeRawOnDelete, removeRawOnAbandon, setRemoveRawOnDelete, setRemoveRawOnAbandon, hydrateConfig } =
			await import('../config');
		setRemoveRawOnDelete(true);
		setRemoveRawOnAbandon(true);
		await hydrateConfig();
		expect(get(removeRawOnDelete)).toBeNull();
		expect(get(removeRawOnAbandon)).toBeNull();
	});

	it('hydrateMetadataProviders fills the provider list, and on a failed fetch keeps it and says so', async () => {
		const list = [{ id: 'tmdb', label: 'TMDb' }];
		globalThis.fetch = vi.fn().mockResolvedValueOnce({ ok: true, json: async () => list }) as unknown as typeof fetch;
		const { hydrateMetadataProviders } = await import('../config');
		const providers = await import('../metadata-providers.svelte');
		expect(await hydrateMetadataProviders()).toBe(true);
		expect(providers.metadataProviders.list).toEqual(list);

		globalThis.fetch = vi.fn().mockRejectedValueOnce(new Error('network')) as unknown as typeof fetch;
		expect(await hydrateMetadataProviders()).toBe(false);
		expect(providers.metadataProviders.list).toEqual(list);
	});
});
