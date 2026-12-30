<script lang="ts">
	import CountdownTimer from '$lib/components/dashboard/CountdownTimer.svelte';
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import type { IconName } from '$lib/ui/icons/icon-names';

	interface Props {
		/** The status text. */
		label: string;
		/** The icon that names the same state, drawn at 20px before the text; the loader is the one that moves. */
		icon: IconName;
		/** When the countdown started; the countdown shows only while this is set. */
		waitStartTime: string | null | undefined;
		/** How long the countdown runs, in seconds. */
		waitSeconds: number;
		/** Whether the countdown is frozen. */
		paused: boolean;
		/** The reason the ripper is holding the countdown, or null when it is not. */
		held: string | null;
		/** Called when the countdown's pause control is pressed. */
		onpause?: () => void;
		/** Called when the countdown's resume control is pressed. */
		onresume?: () => void;
		/** A pause or resume for this disc is in flight. */
		busy?: boolean;
	}

	let { label, icon, waitStartTime, waitSeconds, paused, held, onpause, onresume, busy = false }: Props = $props();
</script>

<div class="disc-review-widget-status-bar">
	<div class="flex items-center gap-2">
		<Glyph name={icon} class="h-5 w-5" />
		<span class="disc-review-widget-status-label">
			{label}
		</span>
	</div>
	<!-- Timed review gate: cosmetic countdown to auto-start (the ripper owns the
			     real clock). Frozen by the global pause OR this disc's own pause. The
			     timer's pause/resume toggles THIS disc only (per-job manual_pause);
			     it's hidden while globally paused since one disc can't un-pause the
			     whole machine. -->
	{#if waitStartTime}
		<CountdownTimer startTime={waitStartTime} {waitSeconds} {paused} {held} inverted {onpause} {onresume} {busy} />
	{/if}
</div>

<style>
	.disc-review-widget-status-bar {
		display: flex;
		align-items: center;
		justify-content: space-between;
		background: color-mix(in srgb, var(--color-primary) 32%, var(--color-surface));
		border-bottom: 1px solid var(--color-border-strong);
		padding: 0.375rem var(--card-inset, 1rem);
	}
	.disc-review-widget-status-label {
		font-size: 1rem;
		line-height: 1.5rem;
		font-weight: 600;
		color: var(--color-primary-text);
	}
</style>
