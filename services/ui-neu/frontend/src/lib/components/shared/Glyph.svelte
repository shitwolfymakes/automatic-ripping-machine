<script lang="ts">
	import type { GlyphName } from '../../ui/glyph-names';
	import { drawingMarkup, strokeAttributes } from '../../ui/icons/icon-pack';
	import { LEGACY_PACK } from '../../ui/icons/legacy-pack';

	interface Props {
		name: GlyphName;
		class?: string;
		/** An accessible name: the icon carries meaning on its own. Without one it is decorative. */
		label?: string;
		/** The pack's filled form, when it draws one; otherwise the outline. */
		filled?: boolean;
	}

	let { name, class: className = '', label, filled = false }: Props = $props();
	// Default size only when the caller sets none, so an explicit `h-3 w-3`
	// never competes with `h-4 w-4` in the cascade. Kept as Tailwind sizing
	// utilities (allowed inline on icons), not the .glyph tile
	// block: this is a bare stroke icon, not a colored tile.
	const sizeClass = $derived(/\b[hw]-/.test(className) ? '' : 'h-4 w-4');
	const classes = $derived(`shrink-0 ${sizeClass} ${className}`);

	const pack = LEGACY_PACK;
	const drawing = $derived(pack.icons[name] ?? { outline: '' });
	const markup = $derived(drawingMarkup(drawing, filled));
	const strokeAttrs = strokeAttributes(pack.style);
</script>

<!-- The markup is pack data compiled into the app (our own modules), never user input, so it is safe to inject. -->
<!-- eslint-disable svelte/no-at-html-tags -->
<svg
	class={classes}
	data-icon={name}
	viewBox={pack.style.viewBox}
	fill={pack.style.fill}
	stroke={strokeAttrs.stroke}
	stroke-width={strokeAttrs['stroke-width']}
	stroke-linecap={strokeAttrs['stroke-linecap']}
	stroke-linejoin={strokeAttrs['stroke-linejoin']}
	role={label ? 'img' : undefined}
	aria-label={label}
	aria-hidden={label ? undefined : 'true'}>{@html markup}</svg
>
<!-- eslint-enable svelte/no-at-html-tags -->
