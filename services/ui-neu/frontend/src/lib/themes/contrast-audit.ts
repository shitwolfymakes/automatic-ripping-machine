/**
 * The contrast floor on a scheme's token values: which text-on-surface,
 * text-on-fill and field-border pairs fall under the WCAG AA ratios.
 */
import type { ColorScheme } from './builtin-schemes';
import { composite, contrastRatio, resolveColor, type Rgba } from './contrast';
import { effectiveTokens, modesOf, type BaseTokens, type Mode } from './effective-tokens';

export interface ContrastFailure {
	mode: Mode;
	/** `text-faint on page`, `on-tag-tv on tag-tv over surface`, `border-field on surface`. */
	pair: string;
	/** Rounded to two places; 0 when a colour could not be resolved. */
	ratio: number;
}

export const TEXT_FLOOR = 4.5;
export const SHAPE_FLOOR = 3;

const SURFACES = ['page', 'surface', 'surface-raised'];
const TEXT_ROLES = [
	'text',
	'text-secondary',
	'text-muted',
	'text-faint',
	'primary-text',
	'danger-text',
	'warning-text',
	'success-text',
	'info-text'
];
const TONES = ['danger', 'warning', 'success', 'info'];
const STATUSES = ['ripping', 'transcoding', 'finishing', 'waiting', 'scanning', 'success', 'error'];
const DEEP_STATUSES = ['identifying', 'waiting', 'active', 'processing', 'success', 'error'];
const TAGS = ['movie', 'tv', 'music', 'iso', 'data', 'video'];

/** [text role, fill role]: the text is laid on the fill. */
export function fillPairs(): [string, string][] {
	return [
		['on-primary', 'primary'],
		...TONES.map((t): [string, string] => [`on-${t}`, t]),
		...STATUSES.map((s): [string, string] => ['on-status', `status-${s}`]),
		...DEEP_STATUSES.map((d): [string, string] => ['on-status-deep', `status-deep-${d}`]),
		...TONES.map((t): [string, string] => [`on-${t}-soft`, `${t}-soft`]),
		...TAGS.map((t): [string, string] => [`on-tag-${t}`, `tag-${t}`]),
		['on-frame-accent', 'frame-accent'],
		['text-muted', 'disabled-fill']
	];
}

type Colour = (role: string) => Rgba | null;

class ModeAudit {
	readonly failures: ContrastFailure[] = [];
	private readonly surfaces: [string, Rgba | null][];

	constructor(
		private readonly mode: Mode,
		private readonly colour: Colour
	) {
		this.surfaces = SURFACES.map((s) => [s, colour(s)]);
	}

	private check(pair: string, fg: Rgba | null, bg: Rgba | null, floor: number): void {
		if (!fg || !bg) {
			this.failures.push({ mode: this.mode, pair: `${pair} (unresolved)`, ratio: 0 });
			return;
		}
		const ratio = contrastRatio(fg, bg);
		if (ratio < floor) this.failures.push({ mode: this.mode, pair, ratio: Math.round(ratio * 100) / 100 });
	}

	textRoles(): void {
		for (const role of TEXT_ROLES) {
			const fg = this.colour(role);
			for (const [name, bg] of this.surfaces) this.check(`${role} on ${name}`, fg, bg, TEXT_FLOOR);
		}
	}

	textOnFills(): void {
		for (const [text, fill] of fillPairs()) {
			const fg = this.colour(text);
			const f = this.colour(fill);
			if (!f || f.a === 1) {
				this.check(`${text} on ${fill}`, fg, f, TEXT_FLOOR);
				continue;
			}
			for (const [name, bg] of this.surfaces) {
				this.check(`${text} on ${fill} over ${name}`, fg, bg && composite(f, bg), TEXT_FLOOR);
			}
		}
	}

	fieldBorder(): void {
		const border = this.colour('border-field');
		for (const [name, bg] of this.surfaces.slice(1)) this.check(`border-field on ${name}`, border, bg, SHAPE_FLOOR);
	}
}

function auditMode(scheme: ColorScheme, mode: Mode, base: BaseTokens): ContrastFailure[] {
	const lookup = effectiveTokens(scheme, mode, base);
	const colour: Colour = (role) => {
		const value = lookup(`--color-${role}`);
		return value === undefined ? null : resolveColor(value, lookup);
	};
	const audit = new ModeAudit(mode, colour);
	audit.textRoles();
	audit.textOnFills();
	audit.fieldBorder();
	return audit.failures;
}

/** Every pair under the floor, for each mode the scheme can show. */
export function auditScheme(scheme: ColorScheme, base: BaseTokens): ContrastFailure[] {
	return modesOf(scheme).flatMap((mode) => auditMode(scheme, mode, base));
}
