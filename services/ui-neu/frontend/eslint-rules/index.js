// ui-neu's own ESLint rules (the `arm` plugin in eslint.config.js).
import noBannedCopyChars from './no-banned-copy-chars.js';
import noInlineAlert from './no-inline-alert.js';
import noInlineSvg from './no-inline-svg.js';

export default {
	meta: { name: 'eslint-plugin-arm' },
	rules: {
		'no-banned-copy-chars': noBannedCopyChars,
		'no-inline-alert': noInlineAlert,
		'no-inline-svg': noInlineSvg
	}
};
