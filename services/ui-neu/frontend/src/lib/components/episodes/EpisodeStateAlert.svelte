<script lang="ts">
	// The Match episodes tab's alerts: the identity could not load, or no
	// episode source is set up; else the disc-scan and after-rip placements
	// disagreeing (first), then the match being a guess (with why, on
	// request) or no source placing the tracks.
	import type { PanelState } from '../../episodes/episode-model';
	import type { PlacementConflict } from '../../episodes/hold';
	import { providersWith } from '$lib/stores/metadata-providers.svelte';
	import Alert from '../shared/Alert.svelte';
	import Glyph from '../shared/Glyph.svelte';

	interface Props {
		/** The first load is still running: no alert yet. */
		loading: boolean;
		loadError: string | null;
		view: PanelState;
		/** A held result's one-line reading and its other reasons. */
		held: { line: string; more: string[] } | null;
		failed: { id: string; label: string; detail: string | null }[];
		/** Both answers of a placement conflict, or null when there is none. */
		conflict: PlacementConflict | null;
		/** The why disclosure is open. The panel owns it, so a new job closes it. */
		whyOpen: boolean;
	}
	let { loading, loadError, view, held, failed, conflict, whyOpen = $bindable() }: Props = $props();

	// The providers that list episodes, as "A, B or C"; before the provider list loads, a generic phrase.
	const episodeProviders = $derived(
		new Intl.ListFormat('en', { type: 'disjunction' }).format(providersWith('episodes').map((p) => p.label)) ||
			'an episode provider'
	);
</script>

{#if loading}
	<!-- first fetch still running: no state to show yet -->
{:else if loadError}
	<Alert tone="danger" title="Could not load the episode match">
		<p class="alert-body">{loadError}</p>
	</Alert>
{:else if view === 'unavailable'}
	<Alert tone="warning" title="No episode source is set up">
		<p class="alert-body">
			ARM needs an episode list from {episodeProviders} to place these tracks. Turn one on in
			<a href="/settings#Identification/episode_sources">Settings > Identification > Identity</a>.
		</p>
	</Alert>
{:else}
	<!-- A conflict and the match state are separate holds: the conflict comes first, then the state. -->
	{#if conflict}
		<Alert
			tone="warning"
			title={`Two matches disagree on ${conflict.tracks === 1 ? 'one track' : `${conflict.tracks} tracks`}`}
			data-testid="placement-conflict"
		>
			<ul class="episode-panel-why-list">
				<li>{`From the disc scan: ${conflict.scan}`}</li>
				<li>{`After the rip: ${conflict.postRip}`}</li>
			</ul>
			<p class="alert-body">
				ARM kept the disc scan answer on those tracks. Pick a source above, or set the tracks by hand.
			</p>
		</Alert>
	{/if}
	{#if view === 'unsure' && held}
		<Alert tone="warning">
			<p class="alert-title episode-panel-hold-line">
				<span>{held.line}</span>
				{#if held.more.length > 0}
					<button
						type="button"
						class="btn btn-ghost btn-sm episode-panel-why"
						aria-label="Why this is a guess"
						aria-expanded={whyOpen}
						onclick={() => (whyOpen = !whyOpen)}><Glyph name="info" /></button
					>
				{/if}
			</p>
			{#if whyOpen}
				<ul class="episode-panel-why-list">
					{#each held.more as reason (reason)}
						<li>{reason}</li>
					{/each}
				</ul>
			{/if}
		</Alert>
	{:else if view === 'nomatch'}
		<Alert tone="info" title="No source could place these tracks">
			{#each failed as f (f.id)}
				<p class="alert-body">{f.label} failed{f.detail ? `: ${f.detail}` : ''}</p>
			{/each}
			<p class="alert-body">Try another source, season or disc number, or set the tracks by hand.</p>
		</Alert>
	{/if}
{/if}

<style>
	.episode-panel-hold-line {
		display: flex;
		align-items: center;
		gap: 0.25rem;
	}
	.episode-panel-why:not(:disabled) {
		min-height: 1.5rem;
		padding: 0 0.25rem;
		color: inherit;
	}
	.episode-panel-why-list {
		margin: 0.25rem 0 0;
		padding-left: 1.25rem;
	}
</style>
