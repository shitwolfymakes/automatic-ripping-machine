<script lang="ts">
	import type { DiagnosticsServiceView, EnvGroupView } from '$lib/types/api.gen';
	import { settingsTabFor } from '$lib/settings/sections';
	import TableGroup from './TableGroup.svelte';

	interface Props {
		groups: EnvGroupView[];
		logLevels: DiagnosticsServiceView[];
		logError?: string | null;
	}

	let { groups, logLevels, logError = null }: Props = $props();

	// Log levels come from a separate endpoint; give them a Logging group even
	// when the environment has none.
	const shown = $derived(
		groups.some((g) => g.name === 'Logging') || (logLevels.length === 0 && !logError)
			? groups
			: [...groups, { name: 'Logging', vars: [] }]
	);

	function fieldHref(tab: string, key: string | null): string {
		const id = settingsTabFor(tab);
		return key ? `#${id}/${key}` : `#${id}`;
	}
</script>

<section class="stack" data-testid="environment-section">
	<h3 class="environment-section-title">Environment</h3>
	{#each shown as g (g.name)}
		<TableGroup name={g.name} count={g.vars.length}>
			<thead>
				<tr>
					<th class="table-header">Variable</th>
					<th class="table-header">Value</th>
					<th class="table-header">Source</th>
				</tr>
			</thead>
			<tbody>
				{#each g.vars as v (v.key)}
					<tr class="table-row" data-testid="env-{v.key}">
						<td class="table-cell"><span class="mono">{v.key}</span></td>
						<td class="table-cell">
							{#if v.secret}
								<span class="badge">{v.is_set ? 'set' : 'not set'}</span>
							{:else}
								<span class="mono environment-section-value">{v.value ?? ''}</span>
							{/if}
							{#if v.effective}
								<a class="environment-section-inuse" href={fieldHref(v.effective.tab, v.effective.setting_key)}
									>in use: {v.effective.value} (Settings, {v.effective.tab})</a
								>
							{/if}
						</td>
						<td class="table-cell">{v.source}</td>
					</tr>
				{/each}
				{#if g.name === 'Logging' && logError}
					<tr class="table-row">
						<td class="table-cell" colspan="3">
							<p class="field-error" data-testid="log-levels-error">{logError}</p>
						</td>
					</tr>
				{/if}
				{#if g.name === 'Logging'}
					{#each logLevels as s (s.name)}
						<tr class="table-row" data-testid="diagnostics-row">
							<td class="table-cell"><span class="mono">{s.name} log level</span></td>
							<td class="table-cell">
								<span class="badge" data-testid="diag-level-{s.name}">{s.log_level}</span>
							</td>
							<td class="table-cell">runtime</td>
						</tr>
					{/each}
				{/if}
			</tbody>
		</TableGroup>
	{/each}
	<p class="panel-hint">
		Read-only. To change a log level, set <code class="mono">ARM_LOG_LEVEL</code> in
		<code class="mono">.env</code> and restart the service.
	</p>
</section>

<style>
	.environment-section-title {
		font-size: 1.125rem;
		line-height: 1.75rem;
		font-weight: 600;
		color: var(--color-text);
	}
	.environment-section-value {
		word-break: break-all;
	}
	.environment-section-inuse {
		display: block;
		font-size: 0.75rem;
		color: var(--color-primary-text);
	}
</style>
