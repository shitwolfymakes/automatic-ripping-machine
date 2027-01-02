<script lang="ts">
	import InlineField from '$lib/components/shared/InlineField.svelte';
	import type { EditableJobField, FactGroup } from '$lib/jobs/fields';

	interface Props {
		/** The facts in the design's columns (buildFactGroups). */
		groups: FactGroup[];
		canEdit: boolean;
		onsave: (field: EditableJobField, raw: string) => Promise<void>;
		ontextsave: (field: 'artist' | 'album', raw: string) => Promise<void>;
	}

	let { groups, canEdit, onsave, ontextsave }: Props = $props();
</script>

<div class="fact-columns-groups">
	{#each groups as group (group.key)}
		<dl class="fact-columns-group" data-group={group.key}>
			{#each group.fields as field (field.label)}
				<div class="fact-columns-row">
					<dt>{field.label}</dt>
					<dd>
						{#if field.link}
							<a
								href={field.link}
								target="_blank"
								rel="noopener noreferrer"
								class="job-detail-metadata-link {field.mono ? 'mono job-detail-metadata-mono' : ''}">{field.value}</a
							>
						{:else if field.edit}
							{@const edit = field.edit}
							<div data-testid="fact-{edit}">
								<InlineField
									label={field.label}
									value={field.raw}
									type="number"
									{canEdit}
									onsave={(raw) => onsave(edit, raw)}
								/>
							</div>
						{:else if field.textEdit}
							{@const textEdit = field.textEdit}
							<div data-testid="fact-{textEdit}">
								<InlineField
									label={field.label}
									value={field.raw}
									type="text"
									{canEdit}
									onsave={(raw) => ontextsave(textEdit, raw)}
								/>
							</div>
						{:else if field.value === '-'}
							<span class="fact-columns-empty">-</span>
						{:else}
							<span
								class={field.mono ? 'block mono job-detail-metadata-mono truncate' : undefined}
								title={field.mono ? field.value : undefined}>{field.value}</span
							>
						{/if}
					</dd>
				</div>
			{/each}
		</dl>
	{/each}
</div>

<style>
	.job-detail-metadata-link {
		color: var(--color-primary-text);
	}
	.job-detail-metadata-link:hover {
		text-decoration: underline;
	}
	.job-detail-metadata-mono {
		font-size: 0.75rem;
		line-height: 1rem;
	}
</style>
