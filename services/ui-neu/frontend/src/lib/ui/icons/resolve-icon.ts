// Turns one of our names into a drawing: the active scheme's pack first, then
// our own pack, then the Material default. A pack that lacks the name falls
// through, so a partial scheme pack never leaves an icon missing.
import { ARM_PACK } from './arm-pack';
import type { IconName } from './icon-names';
import { drawingMarkup, type DrawStyle, type IconPack } from './icon-pack';
import { MATERIAL_PACK } from './material-pack';

export interface ResolvedIcon {
	markup: string;
	style: DrawStyle;
}

export function resolveIcon(name: IconName, schemePack: IconPack<IconName> | undefined, filled = false): ResolvedIcon {
	for (const pack of [schemePack, ARM_PACK]) {
		if (!pack) continue;
		const drawing = pack.icons[name];
		if (drawing) return { markup: drawingMarkup(drawing, filled), style: pack.style };
	}
	return { markup: drawingMarkup(MATERIAL_PACK.icons[name], filled), style: MATERIAL_PACK.style };
}
