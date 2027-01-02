import { writable } from 'svelte/store';
import type { IconName } from '$lib/ui/icons/icon-names';
import type { IconPack } from '$lib/ui/icons/icon-pack';

/** The icon pack the active colour scheme names; undefined when it names none. Glyph reads it first. */
export const schemeIconPack = writable<IconPack<IconName> | undefined>(undefined);
