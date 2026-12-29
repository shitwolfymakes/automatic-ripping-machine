<script lang="ts">
	import NotificationsTab from '$lib/components/notifications/NotificationsTab.svelte';
	import SchemaConfigForm from '$lib/components/settings/SchemaConfigForm.svelte';
	import type { SettingsGroup } from '$lib/types/api.gen';
	import AutoSaveToggle from './AutoSaveToggle.svelte';

	interface Props {
		enabled: boolean;
		ontoggle: (next: boolean) => void;
		/** The Notifications schema group; absent until the schema loads. */
		group?: SettingsGroup;
		config?: Record<string, unknown>;
		onsaved?: (payload: Record<string, unknown>) => void;
	}

	let { enabled, ontoggle, group, config = {}, onsaved }: Props = $props();

	// Event retention applies whether or not notifications are on, so it sits
	// outside the channels area; the master switch above is its own control.
	const historyGroup = $derived(
		group && { ...group, fields: group.fields.filter((f) => f.key === 'event_retention_days') }
	);
</script>

<div class="stack" data-page-section>
	<div>
		<h2 class="settings-page-section-title" data-page-section-title>Notifications</h2>
		<p class="settings-page-description">Manage notification channels - Discord, Slack, webhooks, scripts, and more.</p>
	</div>
	<AutoSaveToggle key="notifications_enabled" label="Enable notifications" checked={enabled} {ontoggle} />
	{#if enabled}
		<NotificationsTab />
	{:else}
		<p class="panel-section settings-page-notifications-off">
			Notifications are disabled. Enable the toggle above to manage channels.
		</p>
	{/if}
	{#if historyGroup && historyGroup.fields.length > 0}
		<section class="panel stack" data-testid="event-history">
			<h3 class="settings-page-subsection-title">Event history</h3>
			<SchemaConfigForm bare group={historyGroup} {config} {onsaved} />
		</section>
	{/if}
</div>

<style>
	.settings-page-section-title {
		font-size: 1.125rem;
		line-height: 1.75rem;
		font-weight: 600;
		color: var(--color-text);
	}
	/* most "muted description under a heading" paragraphs on this page are text-sm (0.875rem/1.25rem),
	   not panel-hint's 0.75rem - panel-hint is sized for a note under a form control, a visibly
	   smaller role. */
	.settings-page-description {
		font-size: 0.875rem;
		line-height: 1.25rem;
		color: var(--color-text-muted);
	}
	.settings-page-subsection-title {
		font-size: 1rem;
		font-weight: 600;
		color: var(--color-text);
	}
	.settings-page-notifications-off {
		text-align: center;
		padding: 1.5rem 1rem;
		font-size: 0.875rem;
		line-height: 1.25rem;
		color: var(--color-text-muted);
	}
</style>
