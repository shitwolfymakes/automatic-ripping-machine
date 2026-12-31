/**
 * Colour math for the token contrast floor: parse the literal forms the
 * scheme entries and tokens.css use, evaluate `var()` and
 * `color-mix(in srgb, ...)`, and compute WCAG 2 contrast ratios.
 */
export interface Rgba {
	r: number;
	g: number;
	b: number;
	/** 0..1 */
	a: number;
}

const KEYWORDS: Record<string, Rgba> = {
	white: { r: 255, g: 255, b: 255, a: 1 },
	black: { r: 0, g: 0, b: 0, a: 1 },
	transparent: { r: 0, g: 0, b: 0, a: 0 }
};

function parseHex(hex: string): Rgba | null {
	const short = hex.length === 3 || hex.length === 4;
	if (!short && hex.length !== 6 && hex.length !== 8) return null;
	const digits = short
		? [...hex].map((d) => d + d)
		: [0, 2, 4, 6].slice(0, hex.length / 2).map((i) => hex.slice(i, i + 2));
	const [r, g, b, a] = digits.map((d) => Number.parseInt(d, 16));
	return { r, g, b, a: a === undefined ? 1 : a / 255 };
}

function parseRgbFunction(args: string): Rgba | null {
	const parts = args
		.replace('/', ' ')
		.split(/[\s,]+/)
		.filter(Boolean)
		.map(Number);
	if (parts.length < 3 || parts.length > 4 || parts.some(Number.isNaN)) return null;
	const [r, g, b, a = 1] = parts;
	return { r, g, b, a };
}

/** A colour literal, or null for anything else (a length, a var(), an unsupported space). */
export function parseColor(text: string): Rgba | null {
	const value = text.trim().toLowerCase();
	if (value in KEYWORDS) return KEYWORDS[value];
	if (value.startsWith('#')) return parseHex(value.slice(1));
	const fn = /^rgba?\((.*)\)$/.exec(value);
	return fn ? parseRgbFunction(fn[1]) : null;
}

/** `color-mix(in srgb, a pa, b pb)`: premultiplied-alpha interpolation. */
export function mixSrgb(a: Rgba, b: Rgba, pa: number, pb: number): Rgba {
	const alpha = a.a * pa + b.a * pb;
	if (alpha === 0) return { r: 0, g: 0, b: 0, a: 0 };
	const channel = (ca: number, cb: number) => (ca * a.a * pa + cb * b.a * pb) / alpha;
	return { r: channel(a.r, b.r), g: channel(a.g, b.g), b: channel(a.b, b.b), a: alpha };
}

/** `fg` laid over an opaque `bg`. */
export function composite(fg: Rgba, bg: Rgba): Rgba {
	if (fg.a === 1) return fg;
	const over = (f: number, b: number) => f * fg.a + b * (1 - fg.a);
	return { r: over(fg.r, bg.r), g: over(fg.g, bg.g), b: over(fg.b, bg.b), a: 1 };
}

function linear(channel: number): number {
	const c = channel / 255;
	return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

/** WCAG relative luminance of an opaque colour. */
export function luminance(c: Rgba): number {
	return 0.2126 * linear(c.r) + 0.7152 * linear(c.g) + 0.0722 * linear(c.b);
}

/** WCAG contrast ratio; a translucent foreground is composited over the background first. */
export function contrastRatio(fg: Rgba, bg: Rgba): number {
	const l1 = luminance(composite(fg, bg));
	const l2 = luminance(bg);
	const [hi, lo] = l1 > l2 ? [l1, l2] : [l2, l1];
	return (hi + 0.05) / (lo + 0.05);
}

export type TokenLookup = (name: string) => string | undefined;

/** Split a function's argument list on top-level commas. */
function splitArgs(args: string): string[] {
	const out: string[] = [];
	let depth = 0;
	let start = 0;
	for (let i = 0; i < args.length; i++) {
		if (args[i] === '(') depth++;
		else if (args[i] === ')') depth--;
		else if (args[i] === ',' && depth === 0) {
			out.push(args.slice(start, i));
			start = i + 1;
		}
	}
	out.push(args.slice(start));
	return out.map((s) => s.trim());
}

/** `rgb(1, 2, 3) 30%` -> the colour and its weight (undefined when none is written). */
function colorAndWeight(part: string, lookup: TokenLookup, seen: Set<string>): [Rgba, number | undefined] | null {
	const m = /^(.*?)\s+(\d*\.?\d+)%$/.exec(part);
	const colour = resolveWithSeen(m ? m[1] : part, lookup, seen);
	if (!colour) return null;
	return [colour, m ? Number(m[2]) / 100 : undefined];
}

function resolveMix(args: string, lookup: TokenLookup, seen: Set<string>): Rgba | null {
	const [space, first, second] = splitArgs(args);
	if (space !== 'in srgb' || first === undefined || second === undefined) return null;
	const a = colorAndWeight(first, lookup, seen);
	const b = colorAndWeight(second, lookup, seen);
	if (!a || !b) return null;
	const pa = a[1] ?? (b[1] === undefined ? 0.5 : 1 - b[1]);
	const pb = b[1] ?? 1 - pa;
	return mixSrgb(a[0], b[0], pa, pb);
}

function resolveWithSeen(value: string, lookup: TokenLookup, seen: Set<string>): Rgba | null {
	const text = value.trim();
	const ref = /^var\((--[\w-]+)\)$/.exec(text);
	if (ref) {
		const name = ref[1];
		const target = lookup(name);
		if (target === undefined || seen.has(name)) return null;
		return resolveWithSeen(target, lookup, new Set(seen).add(name));
	}
	const mix = /^color-mix\((.*)\)$/s.exec(text);
	if (mix) return resolveMix(mix[1], lookup, seen);
	return parseColor(text);
}

/** The colour a token value denotes under `lookup`, or null when it cannot be resolved to one. */
export function resolveColor(value: string, lookup: TokenLookup): Rgba | null {
	return resolveWithSeen(value, lookup, new Set());
}
