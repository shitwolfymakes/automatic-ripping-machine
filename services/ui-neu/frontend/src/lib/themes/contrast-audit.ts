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
const STATUSES = ['ripping', 'transcoding', 'finishing', 'waiting', 'scanning', 'success', 'error'];
/** The text roles laid on the surfaces; the pill text sits on a status tint, so the surface is its floor. */
export const TEXT_ROLES = [
	'text',
	'text-secondary',
	'text-muted',
	'text-faint',
	'primary-text',
	'danger-text',
	'warning-text',
	'success-text',
	'info-text',
	...STATUSES.map((s) => `status-${s}-text`)
];
const TONES = ['danger', 'warning', 'success', 'info'];
const DEEP_STATUSES = ['identifying', 'waiting', 'active', 'processing', 'success', 'error'];
const TAGS = ['movie', 'tv', 'music', 'iso', 'data', 'video'];

/** The job page rail's tiles: [text, fill] per stage, four bright fills and three deep ones. */
const TILE_PAIRS: [string, string][] = [
	['on-status-scanning', 'status-scanning'],
	['on-status-finishing', 'status-finishing'],
	['on-status-waiting', 'status-waiting'],
	['on-status-success', 'status-success'],
	['on-status-ripping', 'status-deep-active'],
	['on-status-transcoding', 'status-deep-processing'],
	['on-status-error', 'status-deep-error']
];
/** The button variants (button.css): [label, fill]. */
const BUTTON_PAIRS: [string, string][] = [
	['btn-label', 'btn-fill'],
	['btn-pressed-label', 'btn-pressed-fill'],
	['text', 'btn-ghost-fill'],
	['on-warning-soft', 'btn-warning-fill'],
	['on-danger-soft', 'btn-danger-fill'],
	['on-btn-success', 'btn-success']
];

const TERMINAL_TAGS = ['backend', 'ripper', 'transcode'];

/** The log panel's [text role, fill role] pairs; a translucent fill sits over `terminal-bg`, never a page surface. */
export function terminalPairs(): [string, string][] {
	return [
		...['ink', 'dim', 'warning', 'danger', 'success', 'link'].map((r): [string, string] => [
			`terminal-${r}`,
			'terminal-bg'
		]),
		['terminal-placeholder', 'terminal-field'],
		['on-terminal-selected', 'terminal-selected'],
		...TERMINAL_TAGS.map((t): [string, string] => [`on-terminal-tag-${t}`, `terminal-tag-${t}`])
	];
}

/** [text role, fill role]: the text is laid on the fill. */
export function fillPairs(): [string, string][] {
	return [
		['on-primary', 'primary'],
		...TILE_PAIRS,
		...BUTTON_PAIRS,
		['accent-3-text', 'tag-tv'],
		['accent-4-text', 'tag-video'],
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

	terminal(): void {
		const panel = this.colour('terminal-bg');
		for (const [text, fill] of terminalPairs()) {
			const fg = this.colour(text);
			const f = this.colour(fill);
			if (!f || f.a === 1) this.check(`${text} on ${fill}`, fg, f, TEXT_FLOOR);
			else this.check(`${text} on ${fill} over terminal-bg`, fg, panel && composite(f, panel), TEXT_FLOOR);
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
	audit.terminal();
	audit.fieldBorder();
	return audit.failures;
}

/** Every pair under the floor, for each mode the scheme can show. */
export function auditScheme(scheme: ColorScheme, base: BaseTokens): ContrastFailure[] {
	return modesOf(scheme).flatMap((mode) => auditMode(scheme, mode, base));
}
