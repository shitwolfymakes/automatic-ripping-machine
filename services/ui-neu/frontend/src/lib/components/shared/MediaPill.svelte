<script lang="ts">
	// A session's or preset's media type as a pill, coloured by type from the
	// tag tokens (--color-tag-<type> / --color-on-tag-<type>, shared with the
	// job type pill in jobs/type.ts), with the media tag edge. data-media
	// selects the pair below.
	import type { MediaType } from '$lib/types/api.gen';
	import { humanizeMediaType } from '$lib/sessions/preset-labels';

	interface Props {
		mediaType: MediaType;
		/** Text in place of the type's own name; the colour still follows mediaType. */
		label?: string;
	}
	let { mediaType, label }: Props = $props();
	const text = $derived(label ?? humanizeMediaType(mediaType));
</script>

<span class="badge badge-sm media-pill" data-media={mediaType} title={text}>
	{text}
</span>

<style>
	/* this pill is rounded px-2 py-0.5 text-xs font-semibold uppercase
	   tracking-wide - badge-sm's own size (0.625rem)/tracking (0.06em)/
	   padding (0 0.375rem) are tuned for the BUILT-IN/RECOMMENDED tag look,
	   visibly smaller than this media pill's text-xs (0.75rem)/tracking-wide
	   (0.025em)/px-2 py-0.5, so both are restated here. */
	.media-pill {
		flex-shrink: 0;
		padding: 0.125rem 0.5rem;
		font-size: 0.75rem;
		line-height: 1rem;
		font-weight: 600;
		letter-spacing: 0.025em;
		/* the media tag edge: 1px of the tag's own text at 40%, so a pale tag keeps a boundary */
		box-shadow: inset 0 0 0 1px color-mix(in srgb, currentColor 40%, transparent);
	}
	.media-pill[data-media='movie'] {
		background: var(--color-tag-movie);
		color: var(--color-on-tag-movie);
	}
	.media-pill[data-media='tv'] {
		background: var(--color-tag-tv);
		color: var(--color-on-tag-tv);
	}
	.media-pill[data-media='music'] {
		background: var(--color-tag-music);
		color: var(--color-on-tag-music);
	}
	.media-pill[data-media='iso'] {
		background: var(--color-tag-iso);
		color: var(--color-on-tag-iso);
	}
	.media-pill[data-media='data'] {
		background: var(--color-tag-data);
		color: var(--color-on-tag-data);
	}
</style>
