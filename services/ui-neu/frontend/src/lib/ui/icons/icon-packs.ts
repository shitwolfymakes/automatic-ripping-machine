// The icon packs a colour scheme may pick, by id. Our own pack and the
// Material default are always in Glyph's chain and are not listed here.

import type { IconName } from './icon-names';
import type { IconPack } from './icon-pack';

export type IconPackRegistry = Readonly<Record<string, IconPack<IconName>>>;

/** Packs a scheme may name through ColorScheme.iconPack, by id. */
export const ICON_PACKS: IconPackRegistry = {};

/**
 * The pack `packs` registers under `id`, or undefined when there is no id or
 * no pack under it. Only the registry's own keys count: the id comes from a
 * theme's JSON, so "constructor" or "__proto__" must not reach Object.prototype.
 */
export function lookupIn(packs: IconPackRegistry, id: string | undefined): IconPack<IconName> | undefined {
	return id !== undefined && Object.hasOwn(packs, id) ? packs[id] : undefined;
}

/** The pack the app registers under `id`, or undefined. */
export function lookupIconPack(id: string | undefined): IconPack<IconName> | undefined {
	return lookupIn(ICON_PACKS, id);
}
