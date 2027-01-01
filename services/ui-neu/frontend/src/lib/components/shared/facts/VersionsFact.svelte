<script lang="ts">
	import type { JobView } from '$lib/types/api.gen';
	import type { JobMetadata } from '$lib/jobs/metadata';
	import SegmentedSwitch from '$lib/components/shared/SegmentedSwitch.svelte';

	interface Props {
		job: JobView;
		jobMeta: JobMetadata;
		/** Shows the policy as a switch; otherwise as text. */
		canEdit: boolean;
		/** A session is set on the job: an unchanged value is its default, else ARM's. */
		sessionApplied: boolean;
		/** Called with the new policy: true for one version per film, false for every version. */
		onsetversions?: (one: boolean) => void | Promise<void>;
	}

	let { job, jobMeta, canEdit, sessionApplied, onsetversions }: Props = $props();

	// A job with no policy of its own ticks one version, as the backend reads it.
	let oneVersion = $derived(job.tick_one_version !== false);
	const VERSION_OPTIONS = [
		{ value: 'one', text: 'One per film' },
		{ value: 'all', text: 'Every version' }
	];
	// The switch shows the stored policy, which a refused change leaves as it was. It is off while a change is
	// saved and read back: until then it still shows the old policy, and a click on that would be dropped.
	let savingVersions = $state(false);

	async function setVersions(policy: string) {
		savingVersions = true;
		try {
			await onsetversions?.(policy === 'one');
		} finally {
			savingVersions = false;
		}
	}
	// Until the operator changes it here, the value is the session's default, or ARM's with no session.
	let versionsHint = $derived(
		jobMeta.versions_overridden ? 'changed for this job' : sessionApplied ? 'from the session' : 'the default'
	);
</script>

<div class="disc-review-widget-row" data-testid="versions-row">
	<dt>Versions</dt>
	<dd>
		{#if canEdit}
			<SegmentedSwitch
				label="Versions to rip"
				options={VERSION_OPTIONS}
				value={oneVersion ? 'one' : 'all'}
				disabled={savingVersions}
				onchange={setVersions}
			/>
		{:else}
			<span class="disc-review-widget-value">{oneVersion ? 'One per film' : 'Every version'}</span>
		{/if}
		<span class="disc-review-widget-muted" data-testid="versions-hint">{versionsHint}</span>
	</dd>
</div>
