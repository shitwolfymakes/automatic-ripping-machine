<script lang="ts">
	// The options of the episode source being previewed: season, disc and
	// tolerance, and Preview again. Presentational - the panel owns the requests.
	import type { RerunForm } from '$lib/jobs/rerun-form';
	import SeasonSelect from './SeasonSelect.svelte';

	interface Props {
		form: RerunForm;
		/** The source's regular seasons; null when the list could not load (the
		 * season is then a number input). */
		seasons: number[] | null;
		busy: boolean;
		onfieldchange: () => void;
		onpreview: () => void;
	}
	let { form = $bindable(), seasons, busy, onfieldchange, onpreview }: Props = $props();
	const uid = $props.id();
</script>

<div class="rerun-panel-fields">
	<div class="field">
		<label class="field-label" for="{uid}-season">Season</label>
		<SeasonSelect
			id="{uid}-season"
			value={form.season}
			{seasons}
			allowScan
			onchange={(v) => {
				form.season = v;
				onfieldchange();
			}}
		/>
	</div>
	<div class="field">
		<label class="field-label" for="{uid}-disc">Disc</label>
		<input
			id="{uid}-disc"
			class="field-control"
			type="number"
			min="1"
			placeholder="-"
			bind:value={form.disc}
			oninput={onfieldchange}
		/>
	</div>
	<div class="field">
		<label class="field-label" for="{uid}-tolerance">Tolerance (s)</label>
		<input
			id="{uid}-tolerance"
			class="field-control"
			type="number"
			min="1"
			max="1800"
			placeholder="Default"
			bind:value={form.tolerance}
			oninput={onfieldchange}
		/>
	</div>
	<button type="button" class="btn rerun-panel-preview" disabled={busy} onclick={onpreview}>
		{busy ? 'Previewing...' : 'Preview again'}
	</button>
</div>

<style>
	.rerun-panel-fields {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(7.5rem, 1fr));
		align-items: end;
		gap: 0.75rem;
	}
	.rerun-panel-preview {
		min-height: var(--control-h);
	}
</style>
