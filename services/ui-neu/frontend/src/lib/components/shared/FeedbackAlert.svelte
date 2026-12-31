<script lang="ts">
	// A settings card's feedback line, green for a success and red for an error.
	import Alert from '$lib/components/shared/Alert.svelte';
	import { reveal } from '$lib/ui/transitions';
	import type { Feedback } from '../../stores/timed-feedback.svelte';

	let { feedback }: { feedback: Feedback | null } = $props();
</script>

{#if feedback}
	<div in:reveal>
		<Alert tone={feedback.type === 'success' ? 'success' : 'danger'} class="mb-3">{feedback.message}</Alert>
	</div>
{/if}
