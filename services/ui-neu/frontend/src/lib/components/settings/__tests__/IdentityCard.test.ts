import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent, within } from '$lib/testing/render';
import IdentityCardHarness from './IdentityCardHarness.svelte';
import { IDENTITY_METAS, IDENTITY_DEFAULTS } from '$lib/__fixtures__/identity-metas';

afterEach(() => cleanup());

const render = (props: Record<string, unknown> = {}) =>
	renderComponent(IdentityCardHarness, {
		props: { initial: { ...IDENTITY_DEFAULTS }, fields: IDENTITY_METAS, ...props }
	});
const step = (n: number) => document.querySelector(`.identity-card-step[data-step="${n}"]`) as HTMLElement;
const preview = () => screen.getByRole('group', { name: 'Identity preview' });
const previewRowLabels = () =>
	within(preview())
		.getAllByTestId(/^identity-preview-(disc|movie|tv|music)$/)
		.map((r) => r.querySelector('.identity-preview-label')?.textContent?.trim());
const pillText = (key: string) =>
	within(screen.getByTestId(`identity-preview-${key}`))
		.queryAllByTestId('identity-preview-pill')
		.map((p) => p.textContent?.replace(/\s+/g, ' ').trim());

describe('IdentityCard', () => {
	it('renders the card root and the Disc kind radiogroup with Blu-ray checked', () => {
		render();
		expect(screen.getByTestId('identity-card')).toBeInTheDocument();
		const group = screen.getByRole('radiogroup', { name: 'Disc kind' });
		const radios = within(group).getAllByRole('radio');
		expect(radios.map((r) => r.textContent?.trim())).toEqual(['Blu-ray', 'DVD', 'CD']);
		expect(within(group).getByRole('radio', { name: 'Blu-ray' })).toHaveAttribute('aria-checked', 'true');
		expect(within(group).getByRole('radio', { name: 'CD' })).toHaveAttribute('aria-checked', 'false');
	});

	it('the Preview block has its caption, the control, then the panel', () => {
		render();
		const caption = screen.getByText('Preview', { selector: '.identity-card-caption' });
		const group = screen.getByRole('radiogroup', { name: 'Disc kind' });
		expect(caption.compareDocumentPosition(group) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
		expect(group.compareDocumentPosition(preview()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
		expect(preview().compareDocumentPosition(step(2)) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
	});

	it('clicking CD leaves Disc and Music only; Blu-ray restores Movies and TV shows', async () => {
		render();
		expect(previewRowLabels()).toEqual(['Disc', 'Movies', 'TV shows']);
		await fireEvent.click(screen.getByRole('radio', { name: 'CD' }));
		expect(screen.getByRole('radio', { name: 'CD' })).toHaveAttribute('aria-checked', 'true');
		expect(previewRowLabels()).toEqual(['Disc', 'Music']);
		expect(pillText('music')).toEqual(['1 MusicBrainz']);
		await fireEvent.click(screen.getByRole('radio', { name: 'Blu-ray' }));
		expect(previewRowLabels()).toEqual(['Disc', 'Movies', 'TV shows']);
	});

	it('unticking OMDb in Step 3 drops its pill and leaves 1 TMDb', async () => {
		render();
		expect(pillText('movie')).toEqual(['1 TMDb', '2 OMDb']);
		const movies = within(step(3)).getByRole('list', { name: 'Movie sources' });
		await fireEvent.click(within(movies).getByRole('checkbox', { name: 'Use OMDb' }));
		expect(pillText('movie')).toEqual(['1 TMDb']);
		expect(pillText('tv')).toEqual(['1 TheDiscDB', '2 TMDb', '3 TVmaze', '4 TVDB']);
	});

	it('step headings are plain sentence-case titles with no number badge', () => {
		render();
		const names = ['Disc database', 'Online lookup', 'Trust'];
		names.forEach((name, i) => {
			expect(within(step(i + 2)).getByRole('heading', { name })).toBeInTheDocument();
		});
		expect(document.querySelector('.identity-card-badge')).toBeNull();
		expect(step(1)).toBeNull();
		expect(screen.queryByText('On the disc')).toBeNull();
	});

	it('Step 2 has the two disc database checkboxes with their chips and descriptions', () => {
		render();
		const s2 = step(2);
		expect(within(s2).getByRole('heading', { name: 'Disc database' })).toBeInTheDocument();
		const discdb = within(s2).getByRole('checkbox', { name: 'TheDiscDB disc map' });
		expect(discdb).toBeChecked();
		expect(within(s2).getByRole('checkbox', { name: 'ARM community database (CRC64)' })).toBeChecked();
		const chips = (key: string) =>
			Array.from(document.getElementById(`setting-${key}`)?.querySelectorAll('.chip') ?? []).map((c) =>
				c.textContent?.trim()
			);
		expect(chips('provider_settings.thediscdb.enabled')).toEqual(['Blu-ray', 'UHD', 'DVD']);
		expect(chips('provider_settings.arm_server.enabled')).toEqual(['DVD']);
		expect(discdb).toHaveAccessibleDescription(
			"Matches the disc itself and names its titles before any online lookup. When it matches, it wins over the disc's labels, and ARM confirms the title with the first online source below. Its episode placements beat the TV show sources while it stays first in the TV shows list. Unticking it here switches TheDiscDB off entirely."
		);
		expect(within(s2).getByRole('checkbox', { name: 'ARM community database (CRC64)' })).toHaveAccessibleDescription(
			"Send a DVD's CRC64 fingerprint to the ARM project's community database and take its title when it has one. DVDs only; no key needed."
		);
	});

	it('Step 3 shows the Movies and TV shows ranked lists with the tolerance under TV, and no Music list', () => {
		render();
		const s3 = step(3);
		expect(within(s3).getByRole('heading', { name: 'Online lookup' })).toBeInTheDocument();
		expect(s3).toHaveTextContent(
			'Tried top to bottom; the first confident match wins. TheDiscDB in the TV shows list is not looked up'
		);
		for (const name of ['Movie sources', 'Episode sources']) {
			expect(within(s3).getByRole('list', { name })).toBeInTheDocument();
		}
		expect(within(s3).queryByRole('list', { name: 'Music sources' })).toBeNull();
		expect(s3.querySelector('#setting-music_sources')).toBeNull();
		expect(within(s3).queryByText('CDDB')).toBeNull();
		expect(within(s3).getAllByText('Rank 1')).toHaveLength(2);
		const tv = s3.querySelector('#setting-episode_sources') as HTMLElement;
		expect(within(tv).getByRole('heading', { name: 'TV shows' })).toBeInTheDocument();
		expect(within(tv).getByRole('spinbutton', { name: 'Episode match tolerance (seconds)' })).toHaveValue(300);
		expect(s3).not.toHaveTextContent('No sources on');
	});

	it('the TV shows list ranks TheDiscDB with its own checkbox and move buttons, and explains the ranking', async () => {
		render();
		const tv = within(step(3)).getByRole('list', { name: 'Episode sources' });
		const use = within(tv).getByRole('checkbox', { name: 'Use TheDiscDB' });
		expect(use).toBeChecked();
		expect(within(tv).getByRole('button', { name: 'Move TheDiscDB up' })).toBeDisabled();
		await fireEvent.click(within(tv).getByRole('button', { name: 'Move TheDiscDB down' }));
		expect(pillText('tv')).toEqual(['1 TMDb', '2 TheDiscDB', '3 TVmaze', '4 TVDB']);
		await fireEvent.click(use);
		expect(pillText('tv')).toEqual(['1 TMDb', '2 TVmaze', '3 TVDB']);
		expect(within(step(2)).getByRole('checkbox', { name: 'TheDiscDB disc map' })).toBeChecked();
		const help = step(3).querySelector('#setting-episode_sources .field-help') as HTMLElement;
		expect(help).toHaveTextContent('With TheDiscDB first, an exact disc match wins.');
		// The list is described by the lookup note and by its own help.
		expect(help).toHaveAttribute('id', 'identity-help-episode_sources');
		expect(tv).toHaveAttribute('aria-describedby', 'identity-help-lookup identity-help-episode_sources');
		expect(within(step(3)).getByRole('list', { name: 'Movie sources' })).toHaveAttribute(
			'aria-describedby',
			'identity-help-lookup'
		);
	});

	it('an empty list shows No sources on under its heading', () => {
		render({ initial: { ...IDENTITY_DEFAULTS, movie_sources: [] } });
		const movies = step(3).querySelector('#setting-movie_sources') as HTMLElement;
		expect(movies).toHaveTextContent('No sources on');
	});

	it('Step 4 stacks the trust boxes with no caption, bound to the auto-apply and pick-best fields', async () => {
		const { component } = render();
		const s4 = step(4);
		expect(within(s4).getByRole('heading', { name: 'Trust' })).toBeInTheDocument();
		expect(s4.querySelector('#identity-trust-caption')).toBeNull();
		expect(within(s4).queryByText('Apply confident matches', { exact: true })).toBeNull();
		const boxes = within(s4).getAllByRole('checkbox');
		const labels = [
			'Apply confident matches | Movies',
			'Apply confident matches | TV shows',
			'Apply confident episode matches | TV shows',
			'Pick the best close match | Movies',
			'Pick the best close match | TV shows',
			'Apply confident matches | Music'
		];
		expect(boxes.map((c) => c.getAttribute('aria-label'))).toEqual(labels);
		for (const l of labels) expect(within(s4).getByText(l)).toBeInTheDocument();
		expect(s4).toHaveTextContent(
			"When off, a match waits on the job page for you to confirm it and the disc is held with no countdown; a TV show's episode placement is then a guess too: still placed, shown amber, and it holds the countdown. Ripping > Review first still holds every disc."
		);
		await fireEvent.click(within(s4).getByRole('checkbox', { name: 'Pick the best close match | Movies' }));
		expect(
			(component as unknown as { getValues: () => Record<string, unknown> }).getValues().movie_auto_pick_best
		).toBe(true);
		await fireEvent.click(within(s4).getByRole('checkbox', { name: 'Apply confident matches | Movies' }));
		expect((component as unknown as { getValues: () => Record<string, unknown> }).getValues().movie_auto_apply).toBe(
			false
		);
		expect(screen.getByTestId('identity-preview-movie')).toHaveTextContent('Waits for review');
		expect(screen.getByTestId('identity-preview-tv')).toHaveTextContent('Applies confident matches');
		await fireEvent.click(within(s4).getByRole('checkbox', { name: 'Apply confident matches | TV shows' }));
		expect((component as unknown as { getValues: () => Record<string, unknown> }).getValues().tv_auto_apply).toBe(
			false
		);
		expect(screen.getByTestId('identity-preview-tv')).toHaveTextContent('Waits for review');
	});

	it('Advanced: ignoring the volume label drops it from disc_hint_sources', async () => {
		const { component } = render();
		const getValues = (component as unknown as { getValues: () => Record<string, unknown> }).getValues;
		expect(screen.getByText('Advanced')).toBeInTheDocument();
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Ignore the volume label' }));
		expect(getValues().disc_hint_sources).toEqual(['bd_title', 'iso_name']);

		await fireEvent.click(screen.getByRole('checkbox', { name: 'Ignore the volume label' }));
		expect(getValues().disc_hint_sources).toEqual(['bd_title', 'iso_name', 'label']);
		expect(screen.getByRole('checkbox', { name: 'Ignore the disc title metadata' })).not.toBeChecked();
		expect(screen.getByRole('checkbox', { name: 'Ignore the ISO file name' })).not.toBeChecked();
		const advanced = document.querySelector('.identity-card-step[data-step="advanced"]') as HTMLElement;
		expect(advanced).toHaveTextContent(
			"For collections where the disc's own text is usually wrong. Fix a single disc from its job page instead."
		);
		expect(advanced).not.toHaveTextContent('With the volume label ignored');
	});

	it('Advanced: each Ignore box has its sub-line', () => {
		render();
		expect(screen.getByRole('checkbox', { name: 'Ignore the disc title metadata' })).toHaveAccessibleDescription(
			"Blu-ray and UHD only. ARM won't use the title stored on the disc and identifies it from the volume label, TheDiscDB and online lookup instead."
		);
		expect(screen.getByRole('checkbox', { name: 'Ignore the volume label' })).toHaveAccessibleDescription(
			"ARM won't use the volume label and identifies the disc from its title metadata, TheDiscDB and online lookup instead. A DVD with no title metadata then gets no automatic title search."
		);
	});

	it('Advanced: ignoring the ISO file name drops only it from disc_hint_sources', async () => {
		const { component } = render();
		const getValues = (component as unknown as { getValues: () => Record<string, unknown> }).getValues;
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Ignore the ISO file name' }));
		expect(getValues().disc_hint_sources).toEqual(['bd_title', 'label']);
		expect(screen.getByRole('checkbox', { name: 'Ignore the ISO file name' })).toHaveAccessibleDescription(
			"Only for ISO rips. ARM won't read the title, season, disc number or year from the file name and identifies the disc from its other text, TheDiscDB and online lookup instead."
		);
	});

	it('disabled renders every control disabled; the segmented control stays usable', async () => {
		render({ disabled: true });
		const card = screen.getByTestId('identity-card');
		const radios = within(card).getAllByRole('radio');
		const controls = Array.from(card.querySelectorAll('input, select, button')).filter(
			(el) => !radios.includes(el as HTMLElement)
		);
		expect(controls.length).toBeGreaterThan(10);
		for (const el of controls) expect(el).toBeDisabled();
		for (const r of radios) expect(r).toBeEnabled();
		await fireEvent.click(screen.getByRole('radio', { name: 'DVD' }));
		expect(screen.getByTestId('identity-preview-disc')).toHaveTextContent(
			'Volume label, then TheDiscDB and ARM community database'
		);
	});

	it('skips a control whose meta is missing instead of throwing', () => {
		render({ fields: IDENTITY_METAS.filter((f) => f.key !== 'provider_settings.arm_server.enabled') });
		expect(screen.queryByRole('checkbox', { name: 'ARM community database (CRC64)' })).not.toBeInTheDocument();
		expect(screen.getByRole('checkbox', { name: 'TheDiscDB disc map' })).toBeInTheDocument();
	});

	it('links every option and source list to the docs of the setting it writes', () => {
		render();
		const ids = (el: HTMLElement) =>
			within(el)
				.getAllByRole('link', { name: /^Docs for/ })
				.map((a) => a.getAttribute('data-field-id'));
		// A disc database's switch is a provider setting: its docs link comes from the provider list.
		expect(ids(step(2))).toEqual([
			'config.provider_settings.thediscdb.enabled',
			'config.provider_settings.arm_server.enabled'
		]);
		const links = within(step(2)).getAllByRole('link', { name: /^Docs for/ });
		expect(links.every((a) => a.getAttribute('href')?.includes('guide/configuring-arm'))).toBe(true);
		expect(ids(step(3))).toEqual(
			expect.arrayContaining([
				'config.movie_sources',
				'config.episode_sources',
				'config.episode_match_tolerance_seconds'
			])
		);
		expect(ids(step(4))).toEqual(
			expect.arrayContaining(['config.movie_auto_apply', 'config.tv_auto_apply', 'config.episode_auto_apply'])
		);
		expect(new Set(ids(document.querySelector('[data-step="advanced"]') as HTMLElement))).toEqual(
			new Set(['config.disc_hint_sources'])
		);
		expect(screen.getByRole('heading', { name: 'Movies' })).toBeInTheDocument();
	});
});
