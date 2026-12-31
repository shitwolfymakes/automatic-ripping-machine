import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { COLOR_SCHEMES } from '../builtin-schemes';
import { auditScheme, fillPairs, terminalPairs, TEXT_ROLES } from '../contrast-audit';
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

	it('audits the Default fixes: pill text on the surfaces, text on each solid status fill, tag and button labels', () => {
		for (const status of ['scanning', 'ripping', 'transcoding', 'finishing', 'waiting', 'success', 'error'])
			expect(TEXT_ROLES).toContain(`status-${status}-text`);
		const pairs = fillPairs();
		for (const status of ['scanning', 'finishing', 'waiting', 'success'])
			expect(pairs).toContainEqual([`on-status-${status}`, `status-${status}`]);
		expect(pairs).toContainEqual(['on-status-ripping', 'status-deep-active']);
		expect(pairs).toContainEqual(['on-status-transcoding', 'status-deep-processing']);
		expect(pairs).toContainEqual(['on-status-error', 'status-deep-error']);
		expect(pairs).toContainEqual(['accent-3-text', 'tag-tv']);
		expect(pairs).toContainEqual(['accent-4-text', 'tag-video']);
		expect(pairs).toContainEqual(['btn-label', 'btn-fill']);
		expect(pairs).toContainEqual(['btn-pressed-label', 'btn-pressed-fill']);
		expect(pairs).toContainEqual(['text', 'btn-ghost-fill']);
		expect(pairs).toContainEqual(['on-warning-soft', 'btn-warning-fill']);
		expect(pairs).toContainEqual(['on-danger-soft', 'btn-danger-fill']);
		expect(pairs).toContainEqual(['on-btn-success', 'btn-success']);
	});

	it('audits the log panel: every terminal text role on the panel, the placeholder on the field, the selection and the tags', () => {
		expect(terminalPairs()).toEqual([
			['terminal-ink', 'terminal-bg'],
			['terminal-dim', 'terminal-bg'],
			['terminal-warning', 'terminal-bg'],
			['terminal-danger', 'terminal-bg'],
			['terminal-success', 'terminal-bg'],
			['terminal-link', 'terminal-bg'],
			['terminal-placeholder', 'terminal-field'],
			['on-terminal-selected', 'terminal-selected'],
			['on-terminal-tag-backend', 'terminal-tag-backend'],
			['on-terminal-tag-ripper', 'terminal-tag-ripper'],
			['on-terminal-tag-transcode', 'terminal-tag-transcode']
		]);
	});

	it('composites a translucent terminal fill over the panel, not over the page surfaces', () => {
		// A light grey label on a 1% primary tint: it fails on the light panel and reads on the dark well,
		// so the audit must composite the tint over terminal-bg (over the page surfaces it would fail in both).
		const blue = COLOR_SCHEMES.find((s) => s.id === 'blue')!;
		const faint: (typeof COLOR_SCHEMES)[number] = {
			...blue,
			id: 'probe',
			tokens: {
				'--color-terminal-selected': 'color-mix(in srgb, var(--color-primary) 1%, transparent)',
				'--color-on-terminal-selected': 'rgb(200, 200, 200)'
			}
		};
		const failures = auditScheme(faint, base).filter((f) => f.pair.includes('on-terminal-selected'));
		expect(failures.map((f) => [f.mode, f.pair])).toEqual([
			['light', 'on-terminal-selected on terminal-selected over terminal-bg']
		]);
	});

	it('records failures only for schemes that exist and are not required to pass', () => {
		const ids = new Set(COLOR_SCHEMES.map((s) => s.id));
		for (const id of Object.keys(KNOWN_FAILURES)) {
			expect(ids.has(id), id).toBe(true);
			expect(MUST_PASS.has(id), id).toBe(false);
		}
	});
});
