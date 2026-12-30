// The icon packs a colour scheme may pick, by id. Our own pack and the
// Material default are always in Glyph's chain and are not listed here.

import type { IconName } from './icon-names';
import type { IconPack } from './icon-pack';

/** Packs a scheme may name through ColorScheme.iconPack, by id. */
export const ICON_PACKS: Readonly<Record<string, IconPack<IconName>>> = {};

/** The registered pack for `id`, or undefined when there is no id or no pack under it. */
export function lookupIconPack(id: string | undefined): IconPack<IconName> | undefined {
	return id === undefined ? undefined : ICON_PACKS[id];
}
