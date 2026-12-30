// The stroke paths Glyph drew before packs existed, as a pack.
import { GLYPH_PATHS, type GlyphName } from '../glyph-names';
import { pathMarkup, type IconDrawing, type IconPack } from './icon-pack';

const icons: Partial<Record<GlyphName, IconDrawing>> = {};
for (const [name, d] of Object.entries(GLYPH_PATHS) as [GlyphName, string][]) {
	icons[name] = { outline: pathMarkup(d) };
}

export const LEGACY_PACK: IconPack<GlyphName> = {
	id: 'legacy',
	style: { viewBox: '0 0 24 24', fill: 'none', stroke: { width: 2, linecap: 'round', linejoin: 'round' } },
	icons
};
