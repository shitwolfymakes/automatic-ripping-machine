// Icons are drawn by the shared Glyph component from a pack a theme can
// replace, so a hand-written <svg> in a component is an icon the packs cannot
// reach. Glyph.svelte renders the one svg element and BrandMark.svelte draws
// the filled brand mark; the config names both in `allow`.

import { basename } from 'node:path';

/** Whether `filename` is one of the `allow` basenames. */
export function isAllowed(filename, allow) {
	return allow.includes(basename(filename));
}

export default {
	meta: {
		type: 'problem',
		docs: { description: 'disallow inline <svg> outside the components that draw icons' },
		schema: [
			{
				type: 'object',
				properties: { allow: { type: 'array', items: { type: 'string' } } },
				additionalProperties: false
			}
		],
		messages: {
			inlineSvg: 'Icons are drawn by Glyph: use <Glyph name="..." /> (BrandMark for a filled brand mark).'
		}
	},
	create(context) {
		const allow = context.options[0]?.allow ?? [];
		if (isAllowed(context.filename, allow)) return {};
		return {
			SvelteElement(node) {
				if (node.kind === 'html' && node.name.type === 'SvelteName' && node.name.name === 'svg') {
					context.report({ node: node.startTag, messageId: 'inlineSvg' });
				}
			}
		};
	}
};
