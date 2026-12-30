// Tests for ui-neu's own ESLint rules. Run with `node --test eslint-rules/`.
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { RuleTester } from 'eslint';
import svelteParser from 'svelte-eslint-parser';
import tsParser from '@typescript-eslint/parser';

import plugin from './index.js';
import noBannedCopyChars, { adviceFor, findBannedChar } from './no-banned-copy-chars.js';

RuleTester.describe = describe;
RuleTester.it = it;

const svelte = new RuleTester({ languageOptions: { parser: svelteParser } });
const ts = new RuleTester({ languageOptions: { parser: tsParser } });

describe('plugin', () => {
	it('exposes the copy-chars rule', () => {
		assert.deepEqual(Object.keys(plugin.rules).sort(), ['no-banned-copy-chars']);
	});
});

describe('findBannedChar', () => {
	it('passes ASCII, accented letters, the no-break space and the degree sign', () => {
		assert.equal(findBannedChar('Plain text, 61°C ok'), null);
		assert.equal(findBannedChar('Volapük, Français, Norsk bokmål'), null);
	});

	it('returns the first banned character', () => {
		assert.equal(findBannedChar('a · b — c'), '·');
	});
});

describe('adviceFor', () => {
	it('names a replacement for known characters and a Glyph for anything else', () => {
		assert.equal(adviceFor('…'), 'use "..."');
		assert.equal(adviceFor('★'), 'use a <Glyph> icon');
	});
});

ts.run('no-banned-copy-chars (TS)', noBannedCopyChars, {
	valid: [
		"const a = 'Paused | 3 new lines';",
		'const b = `${x}-${y}`;',
		'// a comment may say anything — even this\nconst c = 1;',
		"const d = 'Volapük';",
		// an invalid escape in a tagged template has no cooked value
		'tag`\\unicode`;'
	],
	invalid: [
		{
			code: "const a = 'Paused · 3 new';",
			errors: [
				{ messageId: 'banned', data: { ch: '·', code: 'U+00B7', advice: 'use "|" between fields, or "," in prose' } }
			]
		},
		{ code: 'const b = `${x}–${y}`;', errors: [{ messageId: 'banned' }] },
		{ code: "const c = '\\u2014';", errors: [{ messageId: 'banned' }] }
	]
});

svelte.run('no-banned-copy-chars (Svelte)', noBannedCopyChars, {
	valid: [
		{ code: '<p title="a | b">Showing 1-20 of 40</p>', filename: 'a.svelte' },
		{ code: '<!-- comment — fine --><p>ok</p>', filename: 'a.svelte' },
		{ code: '<p>&nbsp;61&deg;C &amp; &lt;</p>', filename: 'a.svelte' },
		{ code: '<style>/* note — fine */ p { color: red; }</style>', filename: 'a.svelte' }
	],
	invalid: [
		{
			code: '<p>Custom&hellip;</p>',
			filename: 'a.svelte',
			errors: [{ messageId: 'banned', data: { ch: '…', code: 'U+2026', advice: 'use "..."' } }]
		},
		{ code: '<p title="a &rarr; b">x</p>', filename: 'a.svelte', errors: [{ messageId: 'banned' }] },
		{ code: '<button>&times;</button>', filename: 'a.svelte', errors: [{ messageId: 'banned' }] },
		{ code: '<span>★ 7.5</span>', filename: 'a.svelte', errors: [{ messageId: 'banned' }] }
	]
});
