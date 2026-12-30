// The default pack: Google Material Symbols (outlined, weight 400), one
// drawing per name in the list, generated into material-paths.gen.ts.
import type { IconName } from './icon-names';
import { pathMarkup, type IconDrawing, type IconPack } from './icon-pack';
import { MATERIAL_PATHS } from './material-paths.gen';

/** A pack that draws every name, so a lookup never comes back empty. */
export interface CompleteIconPack extends IconPack<IconName> {
	icons: Record<IconName, IconDrawing>;
}

function materialDrawing(d: { outline: string; filled?: string }): IconDrawing {
	return d.filled === undefined
		? { outline: pathMarkup(d.outline) }
		: { outline: pathMarkup(d.outline), filled: pathMarkup(d.filled) };
}

const icons = Object.fromEntries(
	Object.entries(MATERIAL_PATHS).map(([name, d]) => [name, materialDrawing(d)])
) as Record<IconName, IconDrawing>;

export const MATERIAL_PACK: CompleteIconPack = {
	id: 'material',
	style: { viewBox: '0 -960 960 960', fill: 'currentColor' },
	icons
};
