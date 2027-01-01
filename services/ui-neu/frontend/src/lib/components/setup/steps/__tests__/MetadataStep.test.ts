// An open arm the coverage tool reports that is Svelte's, not the component's: the text `{lookups}` in the
// skip note compiles to `(lookups) ?? ''`, and `lookups` is always a string.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import type { SetupView } from '$lib/types/api.gen';

vi.mock('$lib/api/settings', () => ({ fetchSettings: () => Promise.reject(new Error('offline')) }));

import MetadataStep from '../MetadataStep.svelte';

const view: SetupView = {
	completed_at: null,
	progress: {},
	current_step: 'metadata',
	admin_default_password: false,
	checklist_dismissed: false
};

afterEach(() => cleanup());

describe('MetadataStep', () => {
	it('lists the keyless services from the provider list under Already working', () => {
		renderComponent(MetadataStep, { props: { view } });
		for (const name of ['TVmaze', 'MusicBrainz', 'ARM community database', 'TheDiscDB']) {
			expect(screen.getByText(name)).toBeInTheDocument();
		}
		expect(screen.getAllByText('No key needed')).toHaveLength(4);
		expect(screen.getByText(/ARM still identifies discs with TVmaze and MusicBrainz,/)).toBeInTheDocument();
	});
});
