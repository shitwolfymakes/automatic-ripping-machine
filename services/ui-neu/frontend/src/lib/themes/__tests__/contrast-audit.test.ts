import { describe, it, expect } from 'vitest';
import type { ColorScheme } from '../builtin-schemes';
import { auditScheme, fillPairs, SHAPE_FLOOR, terminalPairs, TEXT_FLOOR, TEXT_ROLES } from '../contrast-audit';
import { contrastRatio, parseColor } from '../contrast';
import type { BaseTokens } from '../effective-tokens';

// A base where every pair passes: black text on white, white text on a dark fill.
function passingBase(): BaseTokens {
	const light = new Map<string, string>();
	for (const s of ['page', 'surface', 'surface-raised']) light.set(`--color-${s}`, 'white');
	for (const [text, fill] of [...fillPairs(), ...terminalPairs()]) {
		light.set(`--color-${fill}`, 'rgb(20, 20, 120)');
		light.set(`--color-${text}`, 'white');
	}
	// the text roles also sit on fills (muted on the disabled fill, body text on the ghost button): white fills
	for (const t of TEXT_ROLES) light.set(`--color-${t}`, 'black');
	light.set('--color-disabled-fill', 'white');
	light.set('--color-btn-ghost-fill', 'white');
	light.set('--color-border-field', 'rgb(20, 20, 120)');
	return { light, dark: new Map() };
}

function scheme(tokens: Record<string, string>, mode?: 'light' | 'dark'): ColorScheme {
	return { id: 't', label: 't', swatch: '#000', tokens, mode };
}

describe('fillPairs', () => {
	it('lists text-on-fill pairs for primary, the rail tiles, the buttons, the accent tags, the tones, every status and deep status, the soft tints, the tags, the frame accent and the disabled fill', () => {
		const pairs = fillPairs();
		expect(pairs).toContainEqual(['on-primary', 'primary']);
		expect(pairs).toContainEqual(['on-status-waiting', 'status-waiting']);
		expect(pairs).toContainEqual(['on-status-ripping', 'status-deep-active']);
		expect(pairs).toContainEqual(['on-btn-success', 'btn-success']);
		expect(pairs).toContainEqual(['accent-3-text', 'tag-tv']);
		expect(pairs).toContainEqual(['on-warning', 'warning']);
		expect(pairs).toContainEqual(['on-status', 'status-waiting']);
		expect(pairs).toContainEqual(['on-status-deep', 'status-deep-identifying']);
		expect(pairs).toContainEqual(['on-success-soft', 'success-soft']);
		expect(pairs).toContainEqual(['on-tag-video', 'tag-video']);
		expect(pairs).toContainEqual(['on-frame-accent', 'frame-accent']);
		expect(pairs).toContainEqual(['text-muted', 'disabled-fill']);
		expect(pairs).toHaveLength(1 + 7 + 6 + 2 + 4 + 7 + 6 + 4 + 6 + 1 + 1);
	});
});

describe('auditScheme', () => {
	it('floors are the WCAG AA values', () => {
		expect(TEXT_FLOOR).toBe(4.5);
		expect(SHAPE_FLOOR).toBe(3);
	});

	it('reports nothing for a scheme whose every pair passes, in both modes', () => {
		expect(auditScheme(scheme({}), passingBase())).toEqual([]);
	});

	it('audits only the locked mode of a mode-locked scheme', () => {
		const base = passingBase();
		base.dark.set('--color-text-faint', 'white');
		expect(auditScheme(scheme({}, 'light'), base)).toEqual([]);
		expect(auditScheme(scheme({}, 'dark'), base).map((f) => f.mode)).toEqual(['dark', 'dark', 'dark']);
	});

	it('reports a text role under 4.5 on each surface it fails, with the ratio rounded to two places', () => {
		const failures = auditScheme(scheme({ '--color-text-faint': 'rgb(156, 163, 175)' }, 'light'), passingBase());
		const white = { r: 255, g: 255, b: 255, a: 1 };
		const ratio = Math.round(contrastRatio(parseColor('rgb(156, 163, 175)')!, white) * 100) / 100;
		expect(ratio).toBeGreaterThan(2);
		expect(ratio).toBeLessThan(3);
		expect(failures).toEqual([
			{ mode: 'light', pair: 'text-faint on page', ratio },
			{ mode: 'light', pair: 'text-faint on surface', ratio },
			{ mode: 'light', pair: 'text-faint on surface-raised', ratio }
		]);
	});

	it('reports text on an opaque fill once, and on a translucent fill once per surface it is laid over', () => {
		const failures = auditScheme(
			scheme({ '--color-on-primary': 'black', '--color-tag-tv': 'rgb(20 20 120 / 0.3)' }, 'light'),
			passingBase()
		);
		expect(failures.map((f) => f.pair)).toEqual([
			'on-primary on primary',
			'accent-3-text on tag-tv over page',
			'accent-3-text on tag-tv over surface',
			'accent-3-text on tag-tv over surface-raised',
			'on-tag-tv on tag-tv over page',
			'on-tag-tv on tag-tv over surface',
			'on-tag-tv on tag-tv over surface-raised'
		]);
	});

	it('reports a translucent fill over a surface that cannot be resolved', () => {
		const failures = auditScheme(
			scheme({ '--color-page': 'var(--color-nowhere)', '--color-tag-tv': 'rgb(20 20 120 / 0.9)' }, 'light'),
			passingBase()
		);
		expect(failures.map((f) => f.pair)).toContain('on-tag-tv on tag-tv over page (unresolved)');
		expect(failures.map((f) => f.pair)).not.toContain('on-tag-tv on tag-tv over surface');
	});

	it('reports a role that no token declares at all', () => {
		const base = passingBase();
		base.light.delete('--color-frame-accent');
		expect(auditScheme(scheme({}, 'light'), base)).toEqual([
			{ mode: 'light', pair: 'on-frame-accent on frame-accent (unresolved)', ratio: 0 }
		]);
	});

	it('reports a field border under 3:1 on the surface and the raised surface', () => {
		const failures = auditScheme(scheme({ '--color-border-field': 'rgb(240, 240, 240)' }, 'light'), passingBase());
		expect(failures.map((f) => f.pair)).toEqual(['border-field on surface', 'border-field on surface-raised']);
	});

	it('reports a pair whose colour cannot be resolved', () => {
		const failures = auditScheme(scheme({ '--color-primary': 'var(--color-nowhere)' }, 'light'), passingBase());
		expect(failures).toEqual([{ mode: 'light', pair: 'on-primary on primary (unresolved)', ratio: 0 }]);
		const noText = auditScheme(scheme({ '--color-text-faint': '0.5rem' }, 'light'), passingBase());
		expect(noText.map((f) => f.pair)).toEqual([
			'text-faint on page (unresolved)',
			'text-faint on surface (unresolved)',
			'text-faint on surface-raised (unresolved)'
		]);
	});
});
