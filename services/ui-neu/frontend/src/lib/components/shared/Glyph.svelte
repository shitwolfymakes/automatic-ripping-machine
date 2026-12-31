<script lang="ts">
	import type { IconName } from '../../ui/icons/icon-names';
	import { strokeAttributes } from '../../ui/icons/icon-pack';
	import { resolveIcon } from '../../ui/icons/resolve-icon';
	import { schemeIconPack } from '../../stores/icon-pack';

	interface Props {
		name: IconName;
		class?: string;
		/** An accessible name: the icon carries meaning on its own. Without one it is decorative. */
		label?: string;
		/** The pack's filled form, when it draws one; otherwise the outline. */
		filled?: boolean;
	}

	let { name, class: className = '', label, filled = false }: Props = $props();
	// Default size only when the caller sets none, so an explicit `h-3 w-3`
	// never competes with `h-4 w-4` in the cascade. Kept as Tailwind sizing
	// utilities (allowed inline on icons), not the .glyph tile block: this is
	// a bare icon, not a colored tile.
	const sizeClass = $derived(/\b[hw]-/.test(className) ? '' : 'h-4 w-4');
	// The loader is the one icon that moves.
	const spinClass = $derived(name === 'loader' ? 'spin' : '');
	const classes = $derived(`shrink-0 ${sizeClass} ${spinClass} ${className}`);

	const icon = $derived(resolveIcon(name, $schemeIconPack, filled));
	const strokeAttrs = $derived(strokeAttributes(icon.style));
</script>

<!-- The markup is pack data compiled into the app (our own modules), never user input, so it is safe to inject. -->
<!-- eslint-disable svelte/no-at-html-tags -->
<svg
	class={classes}
	data-icon={name}
	viewBox={icon.style.viewBox}
	fill={icon.style.fill}
	stroke={strokeAttrs.stroke}
	stroke-width={strokeAttrs['stroke-width']}
	stroke-linecap={strokeAttrs['stroke-linecap']}
	stroke-linejoin={strokeAttrs['stroke-linejoin']}
	role={label ? 'img' : undefined}
	aria-label={label}
	aria-hidden={label ? undefined : 'true'}>{@html icon.markup}</svg
>
<!-- eslint-enable svelte/no-at-html-tags -->
