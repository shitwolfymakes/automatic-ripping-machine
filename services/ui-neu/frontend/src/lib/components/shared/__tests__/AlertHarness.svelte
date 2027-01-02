<script lang="ts">
	import Alert from '../Alert.svelte';
	import type { ComponentProps } from 'svelte';

	let { body, ...props }: { body: string } & ComponentProps<typeof Alert> = $props();
</script>

<Alert {...props}><p class="alert-body">{body}</p></Alert>
