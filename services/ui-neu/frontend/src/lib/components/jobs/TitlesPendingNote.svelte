<script lang="ts">
	// Shown over a disc's titles while MakeMKV is still reading its own title list.
	import Alert from '$lib/components/shared/Alert.svelte';
</script>

<Alert tone="info" class="mb-2" data-testid="titles-pending">
	Groups are ready from the disc structure. Start rip unlocks when MakeMKV finishes its own list, and titles it leaves
	out then lose their tick box.
</Alert>
