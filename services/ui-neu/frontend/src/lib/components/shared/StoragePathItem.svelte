<script lang="ts">
	// One storage folder's card in System health, saying whether it is there
	// and writable, how much space it has free, and how to fix it when it
	// isn't.
	import type { PathStatus, StorageRoot } from '$lib/types/api.gen';
	import {
		freeLabel,
		pathFix,
		pathState,
		placementLabel,
		storageHelp,
		storageLabel
	} from '$lib/dashboard/system-health';
	import StatusMark from '$lib/components/shared/StatusMark.svelte';
	import { markResult } from '$lib/ui/status-mark';
	import CopyBlock from '$lib/components/shared/CopyBlock.svelte';
	import HealthItem from './HealthItem.svelte';

	let { folder, storage }: { folder: PathStatus; storage: readonly StorageRoot[] | null } = $props();

	const st = $derived(pathState(folder));
</script>

<HealthItem
	testid="system-health-path"
	status={st}
	name={storageLabel(folder.name)}
	path={folder.path}
	description={storageHelp(folder.name)}
>
	{#snippet badge()}
		<span class="badge badge-sm {st === 'ok' ? 'badge-success' : 'badge-danger'}">
			{st === 'ok' ? 'OK' : 'Problem'}
		</span>
	{/snippet}
	{#snippet chips()}
		<span class="chip chip-sm {folder.exists ? 'chip-success' : 'chip-danger'}">
			<StatusMark result={markResult(folder.exists)} />{folder.exists ? 'Exists' : 'Missing'}
		</span>
		<span class="chip chip-sm {folder.writable ? 'chip-success' : 'chip-danger'}">
			<StatusMark result={markResult(folder.writable)} />{folder.writable ? 'Writable' : 'Not writable'}
		</span>
		<span class="chip chip-sm">{freeLabel(storage, folder.name, folder.placement)}</span>
		{#if folder.placement}
			<span class="chip chip-sm">{placementLabel(folder.placement)}</span>
		{/if}
	{/snippet}
	{#if st !== 'ok'}
		{@const fix = pathFix(folder)}
		{#if fix === 'chown'}
			<p class="storage-path-item-hint">
				Host path <code class="mono">{folder.host_path}</code>. Run this on the server, then press Run system check:
			</p>
			<CopyBlock text={`sudo chown -R ${folder.uid}:${folder.gid} ${folder.host_path}`} />
		{:else if fix === 'missing'}
			<p class="storage-path-item-hint">
				ARM cannot see this folder. Check that <code class="mono">{folder.host_path}</code> exists on the server and is mounted
				into the backend container, then restart ARM.
			</p>
		{:else}
			<p class="storage-path-item-hint">Set ARM_HOST_*_PATH in .env so ARM can name the folder to fix.</p>
		{/if}
	{/if}
</HealthItem>

<style>
	/* matches System health's description lines */
	.storage-path-item-hint {
		font-size: 0.875rem;
		line-height: 1.25rem;
		color: var(--color-text-muted);
	}
</style>
