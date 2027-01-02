// What an icon pack is: a map from our icon names to drawings, plus one
// declaration of how the pack draws (view box, fill or stroke). Glyph reads
// the declaration; callers never know which pack drew their icon.

export interface StrokeStyle {
	width: number;
	linecap: 'butt' | 'round' | 'square';
	linejoin: 'miter' | 'round' | 'bevel';
}

export interface DrawStyle {
	viewBox: string;
	fill: 'none' | 'currentColor';
	/** Set when the pack draws strokes; a filled pack leaves it out. */
	stroke?: StrokeStyle;
}

/** Inner SVG markup for one icon: the outline, and a filled form when the pack draws one. */
export interface IconDrawing {
	outline: string;
	filled?: string;
}

export interface IconPack<Name extends string = string> {
	id: string;
	style: DrawStyle;
	icons: Partial<Record<Name, IconDrawing>>;
}

/** The markup of a single path, from its `d` data. */
export function pathMarkup(d: string): string {
	return `<path d="${d}"/>`;
}

/** The stroke attributes Glyph writes on its svg, keyed as SVG spells them. */
export interface StrokeAttributes {
	stroke?: 'currentColor';
	'stroke-width'?: number;
	'stroke-linecap'?: StrokeStyle['linecap'];
	'stroke-linejoin'?: StrokeStyle['linejoin'];
}

/** The stroke attributes for a pack's style: none for a filled pack. */
export function strokeAttributes(style: DrawStyle): StrokeAttributes {
	if (!style.stroke) return {};
	return {
		stroke: 'currentColor',
		'stroke-width': style.stroke.width,
		'stroke-linecap': style.stroke.linecap,
		'stroke-linejoin': style.stroke.linejoin
	};
}

/** The markup to draw: the filled form when asked for and drawn, else the outline. */
export function drawingMarkup(drawing: IconDrawing, filled: boolean): string {
	return filled && drawing.filled ? drawing.filled : drawing.outline;
}
