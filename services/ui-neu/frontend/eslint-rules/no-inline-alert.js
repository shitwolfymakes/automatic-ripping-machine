// Notices are drawn by the shared Alert component, which places the icon of
// its tone, so a hand-written `class="alert ..."` is a notice without one.
// Alert.svelte renders the one .alert element; the config names it in `allow`.

import { isAllowed } from './no-inline-svg.js';

const ALERT_CLASS = /(^|\s)alert(\s|$)/;

/** Whether a class attribute's literal text names the alert block itself (not alert-title or the like). */
export function hasAlertClass(text) {
	return ALERT_CLASS.test(text);
}

/** The literal parts of a class attribute's value, joined; mustache parts count as a separator. */
function literalText(attribute) {
	return attribute.value.map((part) => (part.type === 'SvelteLiteral' ? part.value : ' ')).join('');
}

export default {
	meta: {
		type: 'problem',
		docs: { description: 'disallow the alert block class outside the component that draws notices' },
		schema: [
			{
				type: 'object',
				properties: { allow: { type: 'array', items: { type: 'string' } } },
				additionalProperties: false
			}
		],
		messages: {
			inlineAlert: 'Notices are drawn by Alert: use <Alert tone="...">.'
		}
	},
	create(context) {
		const allow = context.options[0]?.allow ?? [];
		if (isAllowed(context.filename, allow)) return {};
		return {
			SvelteAttribute(node) {
				if (node.key.name === 'class' && hasAlertClass(literalText(node))) {
					context.report({ node, messageId: 'inlineAlert' });
				}
			}
		};
	}
};
