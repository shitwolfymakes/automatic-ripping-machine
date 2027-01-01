// The alert's states are tested through EpisodeMatchPanel.test.ts; this file holds the ones only a bare
// render reaches: the provider list the "no source is set up" alert names.
//
// Open arms the coverage tool reports that are Svelte's, not the component's: each text `{...}` compiles to
// `(...) ?? ''`, and neither can be nullish. The providers phrase in the "no source is set up" body (a string,
// with its own fallback), and a failed source's label in the "no source could place these tracks" list.
import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import { setMetadataProviders } from '$lib/stores/metadata-providers.svelte';
import EpisodeStateAlert from '../EpisodeStateAlert.svelte';

const UNAVAILABLE = {
	loading: false,
	loadError: null,
	view: 'unavailable',
	held: null,
	failed: [],
	conflict: null,
	whyOpen: false
} as const;

afterEach(() => cleanup());

describe('EpisodeStateAlert: no episode source is set up', () => {
	it('names the providers that list episodes', () => {
		renderComponent(EpisodeStateAlert, { props: UNAVAILABLE });
		expect(
			screen.getByText(/ARM needs an episode list from TMDb, TVmaze, or TVDB to place these tracks/)
		).toBeInTheDocument();
	});

	it('names no provider before the provider list has loaded', () => {
		setMetadataProviders([]);
		renderComponent(EpisodeStateAlert, { props: UNAVAILABLE });
		expect(
			screen.getByText(/ARM needs an episode list from an episode provider to place these tracks/)
		).toBeInTheDocument();
	});
});
