<script lang="ts">
	import ConfirmDialog from '../ConfirmDialog.svelte';

	// An open ConfirmDialog carrying one extra control under its message.
</script>

<ConfirmDialog open title="Title" message="Message" onconfirm={() => {}} oncancel={() => {}}>
	<input type="checkbox" aria-label="An option" />
</ConfirmDialog>
