import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { COLOR_SCHEMES } from '../builtin-schemes';
import { auditScheme } from '../contrast-audit';
import { parseTokensCss } from '../effective-tokens';
import { KNOWN_FAILURES } from '../__fixtures__/contrast-known-failures';

// The contrast floor, on token values only. For every built-in scheme and
// every mode it can show, the text roles are checked at 4.5:1 on the page,
// the surface and the raised surface; the text on each fill (primary, the
// tones, the statuses, the soft tints, the tags, the disabled fill) at 4.5:1
// on that fill; and the field border at 3:1 on the surfaces. Default and
// Okabe-Ito must pass outright. Every other built-in scheme matches its
// recorded list of failures exactly, so the list can only shrink.
//
// Limit: colours a scheme sets in its CSS file (a header run, a sidebar
// rule) and schemes uploaded by users are not read here.
const base = parseTokensCss(readFileSync(resolve(__dirname, '../../styles/tokens.css'), 'utf8'));
const MUST_PASS = new Set(['blue', 'okabe-ito']);

describe('token contrast floor', () => {
	it.each(COLOR_SCHEMES.map((s) => [s.id, s] as const))('%s', (id, scheme) => {
		const failures = auditScheme(scheme, base);
		if (MUST_PASS.has(id)) {
			expect(failures, 'this scheme must pass outright').toEqual([]);
		} else {
			expect(failures, 'fix a new failure; delete a listed pair that now passes').toEqual(KNOWN_FAILURES[id] ?? []);
		}
	});

	it('records failures only for schemes that exist and are not required to pass', () => {
		const ids = new Set(COLOR_SCHEMES.map((s) => s.id));
		for (const id of Object.keys(KNOWN_FAILURES)) {
			expect(ids.has(id), id).toBe(true);
			expect(MUST_PASS.has(id), id).toBe(false);
		}
	});
});
