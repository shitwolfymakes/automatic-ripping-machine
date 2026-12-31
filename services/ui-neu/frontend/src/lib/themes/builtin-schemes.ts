export interface ColorScheme {
	id: string;
	label: string;
	/** Hex color for the swatch preview */
	swatch: string;
	/** Lock the theme to light or dark mode when this scheme is active */
	mode?: 'light' | 'dark';
	tokens: Record<string, string>;
	/** Custom CSS injected at runtime */
	css?: string;
	/** Theme author */
	author?: string;
	/** Theme description */
	description?: string;
	/** The id of a registered icon pack (see lib/ui/icons/icon-packs); unset or unknown means the default icons. */
	iconPack?: string;
	/** Whether this is a built-in theme */
	builtin?: boolean;
}

/**
 * Color tokens applied as CSS custom properties on :root.
 * Tailwind v4 references them via `color-mix()` for opacity modifiers.
 * These are the compiled-in fallbacks that work even when the backend is down.
 */
export const COLOR_SCHEMES: ColorScheme[] = [
	{
		id: 'blue',
		label: 'Default',
		swatch: '#3b82f6',
		tokens: {
			'--color-primary': 'rgb(37, 99, 235)', // blue-600
			'--color-primary-hover': 'rgb(29, 78, 216)', // blue-700
			'--color-primary-text': 'rgb(29, 78, 216)', // blue-700
			'--color-primary-text-dark': 'rgb(96, 165, 250)', // blue-400
			'--color-on-primary': 'rgb(255, 255, 255)', // white
			'--color-page': 'rgb(232, 240, 255)', // blue-tinted light
			'--color-page-dark': 'rgb(13, 16, 28)', // dark navy
			'--color-surface': 'rgb(241, 247, 255)', // blue-tinted surface
			'--color-surface-dark': 'rgb(22, 28, 45)', // blue-tinted dark
			'--radius': '0.5rem'
		}
	},
	{
		id: 'sunset',
		label: 'Red Alert',
		swatch: '#ef4444',
		tokens: {
			'--color-primary': 'rgb(220, 38, 38)', // red-600
			'--color-primary-hover': 'rgb(185, 28, 28)', // red-700
			'--color-primary-text': 'rgb(185, 28, 28)', // red-700
			'--color-primary-text-dark': 'rgb(248, 113, 113)', // red-400
			'--color-on-primary': 'rgb(255, 255, 255)', // white
			'--color-page': 'rgb(255, 235, 235)', // red-tinted light
			'--color-page-dark': 'rgb(38, 0, 0)', // dark red
			'--color-surface': 'rgb(255, 243, 243)', // red-tinted surface
			'--color-surface-dark': 'rgb(68, 1, 0)', // red alert dark
			'--radius': '0.5rem'
		}
	},
	{
		id: 'stealth-ops',
		label: 'Stealth',
		swatch: '#ef4444',
		mode: 'dark',
		author: 'Gemini',
		description: 'Tactical monochrome with critical red highlights',
		tokens: {
			'--color-primary': 'rgb(239, 68, 68)',
			'--color-primary-hover': 'rgb(220, 38, 38)',
			'--color-primary-text': 'rgb(248, 113, 113)',
			'--color-primary-text-dark': 'rgb(252, 165, 165)',
			'--color-on-primary': 'rgb(255, 255, 255)',
			'--color-page': 'rgb(10, 10, 10)',
			'--color-page-dark': 'rgb(5, 5, 5)',
			'--color-surface': 'rgb(20, 20, 20)',
			'--color-surface-dark': 'rgb(15, 15, 15)',
			'--radius': '0.5rem'
		},
		css: '[data-scheme="stealth-ops"] .section-frame {\n\tborder: 1px solid #222 !important;\n}\n[data-scheme="stealth-ops"] .section-frame-bar-top {\n\tbackground: #111 !important;\n\tcolor: #666 !important;\n\tborder-bottom: 1px solid #222;\n\ttext-transform: uppercase;\n\tletter-spacing: 0.2em;\n}\n[data-scheme="stealth-ops"] aside:where([data-sidebar]) .nav-item[data-active="true"] {\n\tcolor: #ef4444 !important;\n\tbackground: transparent !important;\n\tborder-right: 2px solid #ef4444;\n}\n[data-scheme="stealth-ops"] [data-progress-fill] {\n\tbackground: #ef4444 !important;\n\tbox-shadow: 0 0 15px rgba(239, 68, 68, 0.4);\n}'
	},
	{
		id: 'library-archive',
		label: 'Library',
		swatch: '#7f1d1d',
		mode: 'light',
		author: 'Gemini',
		description: 'Paper and ink aesthetic for a classic media library feel',
		tokens: {
			'--color-primary': 'rgb(127, 29, 29)',
			'--color-primary-hover': 'rgb(153, 27, 27)',
			'--color-primary-text': 'rgb(127, 29, 29)',
			'--color-primary-text-dark': 'rgb(248, 113, 113)',
			'--color-on-primary': 'rgb(255, 255, 255)',
			'--color-page': 'rgb(250, 247, 240)',
			'--color-page-dark': 'rgb(20, 18, 16)',
			'--color-surface': 'rgb(255, 255, 255)',
			'--color-surface-dark': 'rgb(28, 25, 23)',
			'--radius': '0.5rem'
		},
		css: '[data-scheme="library-archive"] {\n\tfont-family: \'Georgia\', serif;\n}\n[data-scheme="library-archive"] aside:where([data-sidebar]) {\n\tbackground-color: rgb(240, 235, 220) !important;\n\tborder-right: 2px solid #ddd !important;\n}\n[data-scheme="library-archive"] .section-frame-bar-top {\n\tborder-bottom: 2px solid #333 !important;\n\tbackground: transparent !important;\n\tcolor: #333 !important;\n\tfont-family: \'Times New Roman\', serif;\n\tfont-variant: small-caps;\n}\n[data-scheme="library-archive"] [data-progress-fill] {\n\tbackground: #7f1d1d !important;\n\tborder-radius: 0 !important;\n}'
	},
	{
		id: 'synth-retro',
		label: 'Synth Retro',
		swatch: '#ff007f',
		mode: 'dark',
		author: 'Gemini',
		description: '80s neon synthwave aesthetic with pink and violet glows',
		tokens: {
			'--color-primary': 'rgb(255, 0, 127)',
			'--color-primary-hover': 'rgb(220, 0, 110)',
			'--color-primary-text': 'rgb(255, 0, 127)',
			'--color-primary-text-dark': 'rgb(255, 120, 200)',
			'--color-on-primary': 'rgb(255, 255, 255)',
			'--color-page': 'rgb(18, 12, 28)',
			'--color-page-dark': 'rgb(12, 8, 20)',
			'--color-surface': 'rgb(30, 20, 45)',
			'--color-surface-dark': 'rgb(22, 14, 32)',
			'--radius': '0.5rem'
		},
		css: '[data-scheme="synth-retro"] {\n\tfont-family: \'Inter\', sans-serif;\n}\n[data-scheme="synth-retro"] body {\n\tbackground-image: linear-gradient(to bottom, rgb(18, 12, 28) 0%, rgb(12, 8, 20) 100%);\n}\n[data-scheme="synth-retro"] aside:where([data-sidebar]) .nav-item[data-active="true"] {\n\ttext-shadow: 0 0 10px rgb(255, 0, 127);\n\tborder-right: 3px solid rgb(255, 0, 127);\n}\n[data-scheme="synth-retro"] [data-progress-fill] {\n\tbackground: linear-gradient(90deg, rgb(150, 0, 80), rgb(255, 0, 127)) !important;\n\tbox-shadow: 0 0 12px rgba(255, 0, 127, 0.6);\n}'
	},
	{
		id: 'synth-retro-v2',
		label: 'Synth Noir',
		swatch: '#ff007f',
		mode: 'dark',
		author: 'Gemini',
		description: 'Refined vaporwave aesthetic focusing on neon outlines and depth',
		tokens: {
			'--color-primary': 'rgb(255, 0, 127)',
			'--color-primary-hover': 'rgb(220, 0, 110)',
			'--color-primary-text': 'rgb(255, 100, 180)',
			'--color-primary-text-dark': 'rgb(255, 150, 210)',
			'--color-on-primary': 'rgb(255, 255, 255)',
			'--color-page': 'rgb(10, 6, 14)',
			'--color-page-dark': 'rgb(8, 4, 10)',
			'--color-surface': 'rgb(18, 12, 24)',
			'--color-surface-dark': 'rgb(14, 10, 18)',
			'--radius': '0.5rem'
		},
		css: '[data-scheme="synth-retro-v2"] .section-frame {\n\tborder: 1px solid rgba(255, 0, 127, 0.2) !important;\n\tbackground: rgba(255, 0, 127, 0.02) !important;\n\tborder-radius: 4px;\n}\n[data-scheme="synth-retro-v2"] .section-frame-bar-top {\n\tbackground: linear-gradient(90deg, rgba(255, 0, 127, 0.4), transparent) !important;\n\tborder-bottom: 1px solid rgba(255, 0, 127, 0.3);\n\theight: 28px !important;\n}\n[data-scheme="synth-retro-v2"] aside:where([data-sidebar]) {\n\tbackground: linear-gradient(180deg, rgb(14, 10, 18) 0%, rgb(8, 4, 10) 100%) !important;\n\tborder-right: 1px solid rgba(255, 0, 127, 0.1) !important;\n}\n[data-scheme="synth-retro-v2"] [data-progress-track] {\n\tbackground: rgba(255, 0, 127, 0.05) !important;\n\tborder: 1px solid rgba(255, 0, 127, 0.1);\n\theight: 6px !important;\n}\n[data-scheme="synth-retro-v2"] [data-progress-fill] {\n\tbackground: linear-gradient(90deg, #9333ea, #ff007f) !important;\n\tbox-shadow: 0 0 10px rgba(255, 0, 127, 0.5);\n}\n[data-scheme="synth-retro-v2"] aside:where([data-sidebar]) .nav-item[data-active="true"] {\n\tcolor: #ff007f !important;\n\tbackground: rgba(255, 0, 127, 0.05) !important;\n\tborder-left: 3px solid #ff007f;\n\ttext-shadow: 0 0 8px rgba(255, 0, 127, 0.3);\n}'
	},
	{
		id: 'research-outpost',
		label: 'Outpost',
		swatch: '#f97316',
		mode: 'dark',
		author: 'Gemini',
		description: 'Arctic research facility aesthetic with safety orange accents',
		tokens: {
			'--color-primary': 'rgb(249, 115, 22)',
			'--color-primary-hover': 'rgb(234, 88, 12)',
			'--color-primary-text': 'rgb(251, 146, 60)',
			'--color-primary-text-dark': 'rgb(253, 186, 116)',
			'--color-on-primary': 'rgb(255, 255, 255)',
			'--color-page': 'rgb(15, 15, 20)',
			'--color-page-dark': 'rgb(12, 12, 16)',
			'--color-surface': 'rgb(28, 28, 35)',
			'--color-surface-dark': 'rgb(20, 20, 26)',
			'--radius': '0.5rem'
		},
		css: '[data-scheme="research-outpost"] .section-frame {\n\tborder: 1px solid rgba(249, 115, 22, 0.2) !important;\n\tborder-left: 4px solid #f97316 !important;\n}\n[data-scheme="research-outpost"] .section-frame-bar-top {\n\tbackground: linear-gradient(90deg, rgba(249, 115, 22, 0.3), transparent) !important;\n\tborder-bottom: 1px solid rgba(249, 115, 22, 0.2);\n\tcolor: #fdba74 !important;\n}\n[data-scheme="research-outpost"] aside:where([data-sidebar]) {\n\tbackground: #0f0f14 !important;\n\tborder-right: 2px solid #1e1e24 !important;\n}\n[data-scheme="research-outpost"] [data-progress-fill] {\n\tbackground: linear-gradient(90deg, #f97316, #fbbf24) !important;\n}'
	},
	{
		id: 'lcars',
		label: 'LCARS',
		swatch: '#fb923c',
		mode: 'dark',
		tokens: {
			// Primary is the LCARS command blue: it fills every primary
			// surface (buttons, chips, the review widget's status bar). The
			// orange the theme is known for is the FRAME accent, which the
			// sheet sets on .section-frame explicitly rather than by
			// borrowing primary.
			'--color-primary': 'rgb(153, 153, 255)', // lcars blue
			'--color-primary-hover': 'rgb(187, 187, 255)', // lighter blue
			'--color-primary-text': 'rgb(153, 153, 255)', // lcars blue
			'--color-primary-text-dark': 'rgb(153, 153, 255)',
			'--color-on-primary': 'rgb(0, 0, 0)', // black
			'--color-page': 'rgb(0, 0, 0)', // pure black
			'--color-page-dark': 'rgb(0, 0, 0)',
			// Lifted plate, not pure black: a panel painted with the page
			// colour is invisible against it. This is the flattened value of
			// a periwinkle wash (rgba(153, 153, 255, 0.15) over black). The theme sheet paints
			// the shell (header, sidebar) black explicitly.
			'--color-surface': 'rgb(23, 23, 38)',
			'--color-surface-dark': 'rgb(23, 23, 38)',
			'--radius': '20px'
		}
	},
	{
		id: 'coffee',
		label: 'Coffee',
		swatch: '#a0816c',
		mode: 'dark',
		author: 'Gemini',
		description: 'Warm earthy tones inspired by roasted coffee beans',
		tokens: {
			'--color-primary': 'rgb(160, 129, 108)',
			'--color-primary-hover': 'rgb(138, 108, 88)',
			'--color-primary-text': 'rgb(160, 129, 108)',
			'--color-primary-text-dark': 'rgb(235, 219, 178)',
			'--color-on-primary': 'rgb(40, 40, 40)',
			'--color-page': 'rgb(29, 32, 33)',
			'--color-page-dark': 'rgb(29, 32, 33)',
			'--color-surface': 'rgb(40, 40, 40)',
			'--color-surface-dark': 'rgb(40, 40, 40)',
			'--radius': '0.5rem'
		},
		css: '[data-scheme="coffee"] .section-frame {\n\tborder: 1px solid #504945 !important;\n\tborder-radius: var(--radius) !important;\n\toverflow: hidden;\n}\n[data-scheme="coffee"] .section-frame-bar-top {\n\tbackground: #504945 !important;\n\tcolor: #ebdbb2 !important;\n}\n[data-scheme="coffee"] [data-progress-fill] {\n\tbackground: rgb(160, 129, 108) !important;\n}'
	},
	{
		id: 'cinema',
		label: 'Cinema',
		swatch: '#ca8a04',
		mode: 'dark',
		tokens: {
			'--color-primary': 'rgb(212, 175, 55)', // gold
			'--color-primary-hover': 'rgb(188, 155, 40)', // darker gold
			'--color-primary-text': 'rgb(212, 175, 55)', // gold
			'--color-primary-text-dark': 'rgb(212, 175, 55)', // gold
			'--color-on-primary': 'rgb(13, 13, 13)', // cinema black
			'--color-page': 'rgb(26, 26, 26)', // dark gray
			'--color-page-dark': 'rgb(26, 26, 26)', // dark gray
			'--color-surface': 'rgb(13, 13, 13)', // cinema black
			'--color-surface-dark': 'rgb(13, 13, 13)', // cinema black
			'--radius': '0.5rem'
		}
	},
	{
		id: 'royal-archive',
		label: 'Archive',
		swatch: '#fbbf24',
		mode: 'dark',
		author: 'Gemini',
		description: 'Sophisticated navy and gold for a premium archival feel',
		tokens: {
			'--color-primary': 'rgb(251, 191, 36)',
			'--color-primary-hover': 'rgb(245, 158, 11)',
			'--color-primary-text': 'rgb(251, 191, 36)',
			'--color-primary-text-dark': 'rgb(253, 230, 138)',
			'--color-on-primary': 'rgb(0, 0, 0)',
			'--color-page': 'rgb(15, 17, 23)',
			'--color-page-dark': 'rgb(10, 12, 18)',
			'--color-surface': 'rgb(30, 41, 59)',
			'--color-surface-dark': 'rgb(15, 23, 42)',
			'--radius': '0.5rem'
		},
		css: '[data-scheme="royal-archive"] .section-frame {\n\tborder: 1px solid rgba(251, 191, 36, 0.1) !important;\n}\n[data-scheme="royal-archive"] .section-frame-bar-top {\n\tbackground: #1e293b !important;\n\tcolor: #fbbf24 !important;\n\tborder-bottom: 2px solid #fbbf24;\n}\n[data-scheme="royal-archive"] [data-progress-fill] {\n\tbackground: linear-gradient(90deg, #b45309, #fbbf24) !important;\n}\n[data-scheme="royal-archive"] aside:where([data-sidebar]) .nav-item[data-active="true"] {\n\tcolor: #fbbf24 !important;\n\tfont-weight: 900;\n}'
	},
	{
		id: 'royale',
		label: 'Royale',
		swatch: '#facc15',
		mode: 'dark',
		tokens: {
			'--color-primary': 'rgb(0, 123, 255)', // fortnite blue
			'--color-primary-hover': 'rgb(248, 251, 17)', // fortnite yellow
			'--color-primary-text': 'rgb(248, 251, 17)', // yellow
			'--color-primary-text-dark': 'rgb(248, 251, 17)', // yellow
			'--color-on-primary': 'rgb(255, 255, 255)', // white
			'--color-page': 'rgb(5, 5, 5)', // near-black
			'--color-page-dark': 'rgb(5, 5, 5)', // near-black
			'--color-surface': 'rgb(2, 11, 36)', // dark blue
			'--color-surface-dark': 'rgb(2, 11, 36)', // dark blue
			'--radius': '0.5rem'
		}
	},
	{
		id: 'craft',
		label: 'Craft',
		swatch: '#22c55e',
		mode: 'dark',
		tokens: {
			'--color-primary': 'rgb(30, 130, 30)', // darker MC green (readable headers)
			'--color-primary-hover': 'rgb(128, 128, 255)', // MC hover blue
			'--color-primary-text': 'rgb(56, 255, 56)', // MC green
			'--color-primary-text-dark': 'rgb(56, 255, 56)',
			'--color-on-primary': 'rgb(255, 255, 255)', // white
			'--color-page': 'rgb(30, 30, 30)', // dark bg
			'--color-page-dark': 'rgb(30, 30, 30)',
			'--color-surface': 'rgb(49, 49, 49)', // stone
			'--color-surface-dark': 'rgb(49, 49, 49)',
			'--radius': '0px'
		}
	},
	{
		id: 'terminal',
		label: 'Terminal',
		swatch: '#4ade80',
		mode: 'dark',
		tokens: {
			'--color-primary': 'rgb(57, 255, 20)', // terminal green
			'--color-primary-hover': 'rgb(45, 200, 16)', // dimmer green
			'--color-primary-text': 'rgb(57, 255, 20)', // terminal green
			'--color-primary-text-dark': 'rgb(57, 255, 20)', // terminal green
			'--color-on-primary': 'rgb(5, 5, 5)', // near-black
			'--color-page': 'rgb(5, 5, 5)', // CRT black
			'--color-page-dark': 'rgb(5, 5, 5)', // CRT black
			'--color-surface': 'rgb(8, 8, 8)', // barely-off-black
			'--color-surface-dark': 'rgb(8, 8, 8)', // barely-off-black
			'--radius': '0px'
		}
	},
	{
		id: 'forest',
		label: 'Forest',
		swatch: '#10b981',
		tokens: {
			'--color-primary': 'rgb(5, 150, 105)', // emerald-600
			'--color-primary-hover': 'rgb(4, 120, 87)', // emerald-700
			'--color-primary-text': 'rgb(4, 120, 87)', // emerald-700
			'--color-primary-text-dark': 'rgb(110, 231, 183)', // emerald-400
			'--color-on-primary': 'rgb(255, 255, 255)', // white
			'--color-page': 'rgb(228, 248, 238)', // emerald-tinted light
			'--color-page-dark': 'rgb(12, 19, 15)', // dark forest
			'--color-surface': 'rgb(237, 252, 244)', // emerald-tinted surface
			'--color-surface-dark': 'rgb(21, 54, 37)', // emerald-tinted dark
			'--radius': '0.5rem'
		}
	},
	{
		id: 'ocean',
		label: 'Ocean',
		swatch: '#14b8a6',
		tokens: {
			'--color-primary': 'rgb(13, 148, 136)', // teal-600
			'--color-primary-hover': 'rgb(15, 118, 110)', // teal-700
			'--color-primary-text': 'rgb(15, 118, 110)', // teal-700
			'--color-primary-text-dark': 'rgb(94, 234, 212)', // teal-400
			'--color-on-primary': 'rgb(255, 255, 255)', // white
			'--color-page': 'rgb(228, 248, 245)', // teal-tinted light
			'--color-page-dark': 'rgb(12, 19, 20)', // dark teal
			'--color-surface': 'rgb(238, 252, 249)', // teal-tinted surface
			'--color-surface-dark': 'rgb(9, 69, 79)', // teal-tinted dark
			'--radius': '0.5rem'
		}
	},
	{
		id: 'tactical',
		label: 'Tactical',
		swatch: '#2dd4bf',
		mode: 'dark',
		tokens: {
			'--color-primary': 'rgb(0, 120, 100)', // darker teal (readable headers)
			'--color-primary-hover': 'rgb(80, 200, 175)', // dimmer teal
			'--color-primary-text': 'rgb(100, 255, 218)', // teal
			'--color-primary-text-dark': 'rgb(100, 255, 218)',
			// text on a primary fill: the scheme's signal teal, not white
			'--color-on-primary': 'rgb(0, 223, 169)',
			'--color-page': 'rgb(2, 6, 23)', // deep navy
			'--color-page-dark': 'rgb(2, 6, 23)',
			'--color-surface': 'rgb(10, 25, 47)', // navy
			'--color-surface-dark': 'rgb(10, 25, 47)',
			'--radius': '0px'
		}
	},
	{
		id: 'deep-sea-abyss',
		label: 'Deep Sea',
		swatch: '#0ea5e9',
		mode: 'dark',
		author: 'Gemini',
		description: 'Deep oceanic blues with bioluminescent coral accents',
		tokens: {
			'--color-primary': 'rgb(0, 109, 109)',
			'--color-primary-hover': 'rgb(2, 132, 199)',
			'--color-primary-text': 'rgb(56, 189, 248)',
			'--color-primary-text-dark': 'rgb(125, 211, 252)',
			'--color-on-primary': 'rgb(255, 255, 255)',
			'--color-page': 'rgb(6, 10, 15)',
			'--color-page-dark': 'rgb(4, 7, 12)',
			'--color-surface': 'rgb(15, 23, 42)',
			'--color-surface-dark': 'rgb(10, 15, 25)',
			'--radius': '0.5rem'
		},
		css: '[data-scheme="deep-sea-abyss"] .section-frame {\n\tborder: 1px solid rgba(14, 165, 233, 0.1) !important;\n\tbox-shadow: inset 0 0 20px rgba(0, 0, 0, 0.5);\n}\n[data-scheme="deep-sea-abyss"] .section-frame-bar-top {\n\tbackground: rgba(14, 165, 233, 0.2) !important;\n\tcolor: rgb(125, 211, 252) !important;\n\tborder-bottom: 1px solid rgba(14, 165, 233, 0.15);\n}\n[data-scheme="deep-sea-abyss"] .section-frame-bar-bottom {\n\tbackground: rgba(14, 165, 233, 0.1) !important;\n}\n[data-scheme="deep-sea-abyss"] [data-progress-fill] {\n\tbackground: linear-gradient(90deg, #0ea5e9, #2dd4bf) !important;\n}\n[data-scheme="deep-sea-abyss"] aside:where([data-sidebar]) .nav-item:hover {\n\tbackground: linear-gradient(90deg, rgba(14, 165, 233, 0.1), transparent) !important;\n}'
	},
	{
		id: 'nordic-frost',
		label: 'Nordic Frost',
		swatch: '#88c0d0',
		author: 'Gemini',
		description: 'Arctic-inspired dual-mode theme with frosty blues',
		tokens: {
			'--color-primary': 'rgb(136, 192, 208)',
			'--color-primary-hover': 'rgb(129, 161, 193)',
			'--color-primary-text': 'rgb(94, 129, 172)',
			'--color-primary-text-dark': 'rgb(143, 188, 187)',
			'--color-on-primary': 'rgb(46, 52, 64)',
			'--color-page': 'rgb(229, 233, 240)',
			'--color-page-dark': 'rgb(46, 52, 64)',
			'--color-surface': 'rgb(240, 244, 250)',
			'--color-surface-dark': 'rgb(59, 66, 82)',
			'--radius': '0.5rem'
		},
		css: '[data-scheme="nordic-frost"] .section-frame {\n\tborder: 1px solid rgba(136, 192, 208, 0.2) !important;\n}\n[data-scheme="nordic-frost"] .section-frame-bar-top {\n\tbackground: rgba(76, 86, 106, 0.8) !important;\n\tcolor: rgb(236, 239, 244) !important;\n}\n[data-scheme="nordic-frost"] .section-frame-bar-bottom {\n\tbackground: rgba(136, 192, 208, 0.15) !important;\n}\n[data-scheme="nordic-frost"] aside:where([data-sidebar]) .nav-item[data-active="true"] {\n\tbackground: rgba(136, 192, 208, 0.15) !important;\n\tcolor: rgb(94, 129, 172) !important;\n}\n[data-scheme="nordic-frost"] [data-progress-track] {\n\tbackground: rgba(76, 86, 106, 0.3) !important;\n}'
	},
	{
		id: 'solarized-dark',
		label: 'Solarized',
		swatch: '#268bd2',
		mode: 'dark',
		author: 'Gemini',
		description: 'The classic precision-engineered developer theme',
		tokens: {
			'--color-primary': 'rgb(38, 139, 210)',
			'--color-primary-hover': 'rgb(42, 161, 152)',
			'--color-primary-text': 'rgb(38, 139, 210)',
			'--color-primary-text-dark': 'rgb(147, 161, 161)',
			'--color-on-primary': 'rgb(255, 255, 255)',
			'--color-page': 'rgb(0, 43, 54)',
			'--color-page-dark': 'rgb(0, 43, 54)',
			'--color-surface': 'rgb(7, 54, 66)',
			'--color-surface-dark': 'rgb(7, 54, 66)',
			'--radius': '0.25rem'
		},
		css: '[data-scheme="solarized-dark"] {\n\tletter-spacing: 0.02em;\n}\n[data-scheme="solarized-dark"] aside:where([data-sidebar]) {\n\tbackground: #002b36 !important;\n\tborder-right: 1px solid #073642 !important;\n}\n[data-scheme="solarized-dark"] .section-frame-bar-top {\n\tbackground: #073642 !important;\n\tcolor: #93a1a1 !important;\n}'
	},
	{
		id: 'blockbuster',
		label: 'Blockbuster Video',
		swatch: '#2563eb',
		mode: 'dark',
		tokens: {
			'--color-primary': 'rgb(255, 235, 0)', // vibrant yellow
			'--color-primary-hover': 'rgb(215, 200, 0)', // slightly darker yellow
			'--color-primary-text': 'rgb(255, 235, 0)', // yellow
			'--color-primary-text-dark': 'rgb(255, 235, 0)', // yellow
			'--color-on-primary': 'rgb(0, 0, 0)', // black on yellow
			'--color-page': 'rgb(0, 41, 123)', // darker blue page
			'--color-page-dark': 'rgb(0, 41, 123)',
			'--color-surface': 'rgb(0, 51, 153)', // standard blue surface
			'--color-surface-dark': 'rgb(0, 51, 153)',
			'--radius': '0px'
		}
	},
	{
		id: 'vcr-osd',
		label: 'VCR OSD',
		swatch: '#0000bb',
		mode: 'dark',
		author: 'Gemini',
		description: 'Classic 90s blue screen VCR menu aesthetic',
		tokens: {
			'--color-primary': 'rgb(255, 255, 255)',
			'--color-primary-hover': 'rgb(200, 200, 200)',
			'--color-primary-text': 'rgb(255, 255, 255)',
			'--color-primary-text-dark': 'rgb(180, 180, 180)',
			'--color-on-primary': 'rgb(0, 0, 187)',
			'--color-page': 'rgb(0, 0, 187)',
			'--color-page-dark': 'rgb(0, 0, 150)',
			'--color-surface': 'rgb(0, 0, 220)',
			'--color-surface-dark': 'rgb(0, 0, 180)',
			'--radius': '0px'
		},
		css: '[data-scheme="vcr-osd"] {\n\tfont-family: \'Courier New\', monospace !important;\n\ttext-transform: uppercase;\n}\n[data-scheme="vcr-osd"] .section-frame-bar-top {\n\tbackground: white !important;\n\tcolor: #0000bb !important;\n\tfont-weight: 900 !important;\n}\n[data-scheme="vcr-osd"] [data-progress-fill] {\n\tbackground: #00ff00 !important;\n\tbox-shadow: 0 0 10px #00ff00;\n}\n[data-scheme="vcr-osd"] aside:where([data-sidebar]) .nav-item[data-active="true"] {\n\tbackground: white !important;\n\tcolor: #0000bb !important;\n}'
	},
	{
		id: 'glass',
		label: 'Glass',
		swatch: '#818cf8',
		mode: 'dark',
		tokens: {
			'--color-primary': 'rgb(129, 140, 248)', // indigo-400
			'--color-primary-hover': 'rgb(99, 102, 241)', // indigo-500
			'--color-primary-text': 'rgb(165, 180, 252)', // indigo-300
			'--color-primary-text-dark': 'rgb(165, 180, 252)', // indigo-300
			'--color-on-primary': 'rgb(255, 255, 255)', // white
			'--color-page': 'rgb(15, 23, 42)', // slate-900
			'--color-page-dark': 'rgb(15, 23, 42)', // slate-900
			'--color-surface': 'rgb(30, 27, 75)', // indigo-950
			'--color-surface-dark': 'rgb(30, 27, 75)', // indigo-950
			'--radius': '0.5rem'
		}
	},
	{
		id: 'tokyo-night',
		label: 'Tokyo Night',
		swatch: '#7aa2f7',
		mode: 'dark',
		author: 'Gemini',
		description: 'Modern sleek aesthetic with deep blues and neon accents',
		tokens: {
			'--color-primary': 'rgb(122, 162, 247)',
			'--color-primary-hover': 'rgb(187, 154, 247)',
			'--color-primary-text': 'rgb(122, 162, 247)',
			'--color-primary-text-dark': 'rgb(158, 206, 106)',
			'--color-on-primary': 'rgb(26, 27, 38)',
			'--color-page': 'rgb(26, 27, 38)',
			'--color-page-dark': 'rgb(15, 15, 21)',
			'--color-surface': 'rgb(36, 37, 52)',
			'--color-surface-dark': 'rgb(22, 22, 30)',
			'--radius': '0.5rem'
		},
		css: '[data-scheme="tokyo-night"] .section-frame {\n\tborder: 1px solid rgba(122, 162, 247, 0.1) !important;\n}\n[data-scheme="tokyo-night"] .section-frame-bar-top {\n\tbackground: rgba(122, 162, 247, 0.15) !important;\n\tcolor: rgb(122, 162, 247) !important;\n}\n[data-scheme="tokyo-night"] .section-frame-bar-bottom {\n\tbackground: rgba(122, 162, 247, 0.08) !important;\n}\n[data-scheme="tokyo-night"] aside:where([data-sidebar]) .nav-item[data-active="true"] {\n\tcolor: #7aa2f7 !important;\n\tbackground: rgba(122, 162, 247, 0.1) !important;\n}\n[data-scheme="tokyo-night"] [data-progress-fill] {\n\tbackground: linear-gradient(90deg, #7aa2f7, #bb9af7) !important;\n}'
	},
	{
		id: 'violet',
		label: 'Grape',
		swatch: '#a855f7',
		tokens: {
			'--color-primary': 'rgb(147, 51, 234)', // purple-600
			'--color-primary-hover': 'rgb(126, 34, 206)', // purple-700
			'--color-primary-text': 'rgb(126, 34, 206)', // purple-700
			'--color-primary-text-dark': 'rgb(192, 132, 252)', // purple-400
			'--color-on-primary': 'rgb(255, 255, 255)', // white
			'--color-page': 'rgb(243, 235, 255)', // purple-tinted light
			'--color-page-dark': 'rgb(16, 13, 26)', // dark violet
			'--color-surface': 'rgb(247, 243, 255)', // purple-tinted surface
			'--color-surface-dark': 'rgb(48, 22, 92)', // grape dark
			'--radius': '0.5rem'
		}
	},
	{
		id: 'retro-console',
		label: '90s Console',
		swatch: '#7c3aed',
		author: 'Gemini',
		description: 'Industrial gray and royal purple inspired by 32-bit consoles',
		tokens: {
			'--color-primary': 'rgb(124, 58, 237)',
			'--color-primary-hover': 'rgb(109, 40, 217)',
			'--color-primary-text': 'rgb(109, 40, 217)',
			'--color-primary-text-dark': 'rgb(167, 139, 250)',
			'--color-on-primary': 'rgb(255, 255, 255)',
			'--color-page': 'rgb(209, 213, 219)',
			'--color-page-dark': 'rgb(17, 24, 39)',
			'--color-surface': 'rgb(229, 231, 235)',
			'--color-surface-dark': 'rgb(31, 41, 55)',
			'--radius': '0px'
		},
		css: '[data-scheme="retro-console"] .section-frame {\n\tborder: 2px solid #4b5563 !important;\n\tbox-shadow: 2px 2px 0px #000;\n}\n[data-scheme="retro-console"] .section-frame-bar-top {\n\tbackground: rgb(124, 58, 237) !important;\n\tcolor: white !important;\n\ttext-transform: uppercase;\n\tclip-path: polygon(0 0, 98% 0, 100% 100%, 0% 100%);\n\tletter-spacing: 0.15em;\n\tfont-weight: 800;\n}\n[data-scheme="retro-console"] aside:where([data-sidebar]) .nav-item[data-active="true"] {\n\tbox-shadow: inset 4px 0 0 rgb(124, 58, 237);\n\ttext-shadow: 0 0 8px rgba(124, 58, 237, 0.5);\n}\n[data-scheme="retro-console"] [data-progress-track] {\n\tbackground: #000 !important;\n\tborder: 1px solid #4b5563;\n}'
	},
	{
		id: 'hollywood-video-v2',
		label: 'Hollywood Video',
		swatch: '#4c1d95',
		mode: 'dark',
		tokens: {
			'--color-primary': 'rgb(217, 11, 28)', // #D90B1C Red
			'--color-primary-hover': 'rgb(170, 8, 22)', // darker red
			'--color-primary-text': 'rgb(242, 183, 5)', // #F2B705 Gold
			'--color-primary-text-dark': 'rgb(242, 183, 5)', // #F2B705 Gold
			'--color-on-primary': 'rgb(255, 255, 255)', // White on Red
			'--color-page': 'rgb(22, 14, 38)', // #160E26 Deep Purple
			'--color-page-dark': 'rgb(22, 14, 38)', // #160E26 Deep Purple
			'--color-surface': 'rgb(35, 22, 64)', // #231640 Purple
			'--color-surface-dark': 'rgb(35, 22, 64)', // #231640 Purple
			'--radius': '0.5rem'
		}
	},
	{
		id: 'dracula-pro',
		label: 'Dracula',
		swatch: '#bd93f9',
		mode: 'dark',
		author: 'Gemini',
		description: "The world's most popular dark theme with vibrant purple accents",
		tokens: {
			'--color-primary': 'rgb(189, 147, 249)',
			'--color-primary-hover': 'rgb(255, 121, 198)',
			'--color-primary-text': 'rgb(189, 147, 249)',
			'--color-primary-text-dark': 'rgb(139, 233, 253)',
			'--color-on-primary': 'rgb(40, 42, 54)',
			'--color-page': 'rgb(40, 42, 54)',
			'--color-page-dark': 'rgb(33, 34, 44)',
			'--color-surface': 'rgb(68, 71, 90)',
			'--color-surface-dark': 'rgb(40, 42, 54)',
			'--radius': '0.5rem'
		},
		css: '[data-scheme="dracula-pro"] .section-frame {\n\tborder: 1px solid rgba(189, 147, 249, 0.15) !important;\n\tborder-radius: var(--radius) !important;\n\toverflow: hidden;\n}\n[data-scheme="dracula-pro"] .section-frame-bar-top {\n\tbackground: #44475a !important;\n\tcolor: #f8f8f2 !important;\n}\n[data-scheme="dracula-pro"] .section-frame-bar-bottom {\n\tbackground: #44475a !important;\n}\n[data-scheme="dracula-pro"] [data-progress-fill] {\n\tbackground: linear-gradient(90deg, #bd93f9, #ff79c6) !important;\n}\n[data-scheme="dracula-pro"] aside:where([data-sidebar]) .nav-item[data-active="true"] {\n\tborder-left: 2px solid #ff79c6;\n\tbackground: rgba(189, 147, 249, 0.1) !important;\n}'
	},
	{
		id: 'gaming',
		label: 'Gaming',
		swatch: '#d946ef',
		mode: 'dark',
		tokens: {
			'--color-primary': 'rgb(0, 135, 164)', // darker neon blue (headers)
			'--color-primary-hover': 'rgb(188, 19, 254)', // neon purple
			'--color-primary-text': 'rgb(0, 210, 255)', // neon blue
			'--color-primary-text-dark': 'rgb(0, 210, 255)', // neon blue
			'--color-on-primary': 'rgb(255, 255, 255)', // white
			'--color-page': 'rgb(5, 5, 10)', // bg dark
			'--color-page-dark': 'rgb(5, 5, 10)', // bg dark
			'--color-surface': 'rgb(12, 12, 18)', // surface
			'--color-surface-dark': 'rgb(12, 12, 18)', // surface
			'--radius': '0px'
		}
	},
	{
		id: 'rose',
		label: 'Rose',
		swatch: '#ec4899',
		tokens: {
			'--color-primary': 'rgb(219, 39, 119)', // pink-600
			'--color-primary-hover': 'rgb(190, 24, 93)', // pink-700
			'--color-primary-text': 'rgb(190, 24, 93)', // pink-700
			'--color-primary-text-dark': 'rgb(244, 114, 182)', // pink-400
			'--color-on-primary': 'rgb(255, 255, 255)', // white
			'--color-page': 'rgb(252, 232, 243)', // pink-tinted light
			'--color-page-dark': 'rgb(47, 0, 23)', // dark rose
			'--color-surface': 'rgb(253, 242, 249)', // pink-tinted surface
			'--color-surface-dark': 'rgb(132, 28, 81)', // rose dark
			'--radius': '0.5rem'
		}
	},
	{
		id: 'winamp-97',
		label: 'Winamp 97',
		swatch: '#00ff00',
		mode: 'dark',
		author: 'Gemini',
		description:
			'Classic Winamp chassis: steel panels, equalizer titlebars, hardware buttons, LED meters, Silkscreen bitmap type',
		tokens: {
			'--color-primary': 'rgb(0, 255, 0)',
			'--color-primary-hover': 'rgb(51, 255, 51)',
			'--color-primary-text': 'rgb(0, 255, 0)',
			'--color-primary-text-dark': 'rgb(0, 255, 0)',
			'--color-on-primary': 'rgb(0, 0, 0)',
			'--color-page': 'rgb(14, 15, 24)',
			'--color-page-dark': 'rgb(14, 15, 24)',
			'--color-surface': 'rgb(34, 36, 56)',
			'--color-surface-dark': 'rgb(34, 36, 56)',
			'--radius': '0px',
			'--font-family': "'Trebuchet MS', Tahoma, sans-serif",
			'--logo-filter': 'brightness(0) invert(58.5%) sepia(100%) saturate(400%) hue-rotate(9deg) brightness(93%)' // solid #D4AA04
		}
	},
	{
		// The Okabe-Ito colour-blind-safe palette (docs/plans/2026-12-30-okabe-ito-handoff.md).
		// Every colour is a token here; static/themes/okabe-ito.css carries only shape rules.
		// Five of the seven status colours are brightened so black text reads on all of them.
		id: 'okabe-ito',
		label: 'Okabe-Ito',
		swatch: '#0072B2',
		description: 'The Okabe-Ito colour-blind-safe palette, black text on every fill',
		tokens: {
			// surfaces: neutral grey with a faint blue cast
			'--color-page': 'rgb(238, 242, 246)',
			'--color-page-dark': 'rgb(13, 17, 23)',
			'--color-surface': 'rgb(250, 252, 253)',
			'--color-surface-dark': 'rgb(23, 29, 38)',
			'--color-surface-raised': 'rgb(254, 254, 254)',
			'--color-surface-raised-dark': 'rgb(37, 43, 51)',
			// text: muted is darker than the default in light (7.34:1 on the surface)
			'--color-text': 'rgb(17, 24, 39)',
			'--color-text-dark': 'rgb(243, 244, 246)',
			'--color-text-secondary': 'rgb(55, 65, 81)',
			'--color-text-secondary-dark': 'rgb(209, 213, 219)',
			// the neutral strong border (buttons, outlined tags) is the chip grey, so a button on a dark
			// row keeps a visible edge
			'--color-border-strong': 'rgb(209, 213, 219)',
			'--color-border-strong-dark': 'rgb(75, 85, 99)',
			// primary: Okabe blue, white text; links darker in light, sky in dark
			'--color-primary': 'rgb(0, 114, 178)', // #0072B2
			'--color-primary-hover': 'rgb(0, 90, 141)',
			'--color-on-primary': 'rgb(255, 255, 255)',
			'--color-primary-text': 'rgb(3, 100, 157)',
			'--color-primary-text-dark': 'rgb(86, 180, 233)', // #56B4E9
			// status: the same seven fills in both modes, black text on each
			'--color-status-scanning': 'rgb(86, 180, 233)', // sky #56B4E9
			'--color-status-ripping': 'rgb(0, 148, 231)', // blue, brightened #0094E7
			'--color-status-transcoding': 'rgb(245, 145, 200)', // purple, brightened #F591C8
			'--color-status-finishing': 'rgb(255, 176, 0)', // orange, brightened #FFB000
			'--color-status-waiting': 'rgb(240, 228, 66)', // yellow #F0E442
			'--color-status-success': 'rgb(0, 205, 149)', // green, brightened #00CD95
			'--color-status-error': 'rgb(255, 113, 0)', // vermilion, brightened #FF7100
			'--color-on-status': 'rgb(0, 0, 0)',
			'--color-on-status-deep': 'rgb(0, 0, 0)',
			// the job page's large badge takes the same fills as the small ones
			'--color-status-deep-identifying': 'rgb(86, 180, 233)',
			'--color-status-deep-waiting': 'rgb(240, 228, 66)',
			'--color-status-deep-active': 'rgb(0, 148, 231)',
			'--color-status-deep-processing': 'rgb(245, 145, 200)',
			'--color-status-deep-success': 'rgb(0, 205, 149)',
			'--color-status-deep-error': 'rgb(255, 113, 0)',
			// accents stay inside the palette: orange, blue, purple, sky
			'--color-accent-1': 'rgb(255, 176, 0)',
			'--color-accent-2': 'rgb(0, 148, 231)',
			'--color-accent-3': 'rgb(245, 145, 200)',
			'--color-accent-4': 'rgb(86, 180, 233)',
			// tones: the fills (bars, toggles, borders, solid notices) are the bright status colours in both
			// modes, under black text. Tone-coloured text reads the -text tokens: a dark shade in light
			// (4.5:1 on the page and surface) and the bright colour in dark. The soft fill is a tint of the
			// bright colour over the mode's surface, as in every scheme, and on-<tone>-soft is the tone's
			// text colour.
			'--color-success': 'rgb(0, 205, 149)',
			'--color-success-text': 'rgb(0, 122, 89)', // #007A59
			'--color-success-text-dark': 'rgb(0, 205, 149)',
			'--color-success-soft': 'rgb(200, 243, 232)',
			'--color-success-soft-dark': 'rgb(18, 64, 60)',
			'--color-on-success-soft': 'rgb(0, 120, 87)',
			'--color-on-success-soft-dark': 'rgb(0, 205, 149)',
			'--color-warning': 'rgb(240, 228, 66)',
			'--color-warning-text': 'rgb(111, 106, 31)', // #6F6A1F
			'--color-warning-text-dark': 'rgb(240, 228, 66)',
			'--color-warning-soft': 'rgb(248, 247, 216)',
			'--color-warning-soft-dark': 'rgb(66, 69, 44)',
			'--color-on-warning-soft': 'rgb(111, 106, 31)',
			'--color-on-warning-soft-dark': 'rgb(240, 228, 66)',
			'--color-danger': 'rgb(255, 113, 0)',
			'--color-danger-text': 'rgb(176, 78, 0)', // #B04E00
			'--color-danger-text-dark': 'rgb(255, 113, 0)',
			'--color-danger-soft': 'rgb(251, 224, 202)',
			'--color-danger-soft-dark': 'rgb(69, 46, 30)',
			'--color-on-danger-soft': 'rgb(167, 74, 0)',
			'--color-on-danger-soft-dark': 'rgb(255, 113, 0)',
			'--color-info': 'rgb(86, 180, 233)',
			'--color-info-text': 'rgb(3, 100, 157)', // the link blue
			'--color-info-text-dark': 'rgb(86, 180, 233)',
			'--color-info-soft': 'rgb(217, 238, 249)',
			'--color-info-soft-dark': 'rgb(36, 59, 77)',
			'--color-on-info-soft': 'rgb(3, 100, 157)',
			'--color-on-info-soft-dark': 'rgb(86, 180, 233)',
			// text on a solid tone fill: black on the bright fills in both modes
			'--color-on-tone': 'rgb(0, 0, 0)',
			// session and media tags: blue, purple, green, yellow, orange, black text
			'--color-tag-movie': 'rgb(0, 148, 231)',
			'--color-on-tag-movie': 'rgb(0, 0, 0)',
			'--color-tag-tv': 'rgb(245, 145, 200)',
			'--color-on-tag-tv': 'rgb(0, 0, 0)',
			'--color-tag-music': 'rgb(0, 205, 149)',
			'--color-on-tag-music': 'rgb(0, 0, 0)',
			'--color-tag-iso': 'rgb(240, 228, 66)',
			'--color-on-tag-iso': 'rgb(0, 0, 0)',
			'--color-tag-data': 'rgb(255, 176, 0)',
			'--color-on-tag-data': 'rgb(0, 0, 0)',
			// the Video soft tag stays a tint (sky) with secondary text, as the sheet draws it
			'--color-tag-video': 'rgb(217, 238, 249)',
			'--color-tag-video-dark': 'rgb(36, 59, 77)',
			'--color-on-tag-video': 'rgb(55, 65, 81)',
			'--color-on-tag-video-dark': 'rgb(209, 213, 219)',
			// the accent text roles follow the tags they colour: black on the purple Series tag, the Video
			// tag's secondary text on its sky tint (the music result's type tag reads accent-3-text)
			'--color-accent-3-text': 'rgb(0, 0, 0)',
			'--color-accent-4-text': 'rgb(55, 65, 81)',
			'--color-accent-4-text-dark': 'rgb(209, 213, 219)',
			// the small status pills are a tint of the status colour under body text
			'--color-status-scanning-text': 'rgb(17, 24, 39)',
			'--color-status-scanning-text-dark': 'rgb(243, 244, 246)',
			'--color-status-ripping-text': 'rgb(17, 24, 39)',
			'--color-status-ripping-text-dark': 'rgb(243, 244, 246)',
			'--color-status-transcoding-text': 'rgb(17, 24, 39)',
			'--color-status-transcoding-text-dark': 'rgb(243, 244, 246)',
			'--color-status-finishing-text': 'rgb(17, 24, 39)',
			'--color-status-finishing-text-dark': 'rgb(243, 244, 246)',
			'--color-status-waiting-text': 'rgb(17, 24, 39)',
			'--color-status-waiting-text-dark': 'rgb(243, 244, 246)',
			'--color-status-success-text': 'rgb(17, 24, 39)',
			'--color-status-success-text-dark': 'rgb(243, 244, 246)',
			'--color-status-error-text': 'rgb(17, 24, 39)',
			'--color-status-error-text-dark': 'rgb(243, 244, 246)',
			// the job page rail's tiles keep the bright fills with black text
			'--color-on-status-scanning': 'rgb(0, 0, 0)',
			'--color-on-status-ripping': 'rgb(0, 0, 0)',
			'--color-on-status-transcoding': 'rgb(0, 0, 0)',
			'--color-on-status-finishing': 'rgb(0, 0, 0)',
			'--color-on-status-waiting': 'rgb(0, 0, 0)',
			'--color-on-status-success': 'rgb(0, 0, 0)',
			'--color-on-status-error': 'rgb(0, 0, 0)',
			// the success button is the bright green with black text (hover: 12% black over it); the warning
			// and danger buttons are raised boxes with a tone border (the sheet below), so their fill tokens
			// are the raised surface
			'--color-btn-success': 'rgb(0, 205, 149)',
			'--color-btn-success-hover': 'rgb(0, 180, 131)',
			'--color-on-btn-success': 'rgb(0, 0, 0)',
			'--color-btn-warning-fill': 'rgb(254, 254, 254)',
			'--color-btn-warning-fill-dark': 'rgb(37, 43, 51)',
			'--color-btn-danger-fill': 'rgb(254, 254, 254)',
			'--color-btn-danger-fill-dark': 'rgb(37, 43, 51)',
			'--radius': '0.5rem'
		},
		// static/themes/okabe-ito.css verbatim (okabe-ito-css.test.ts keeps the two equal)
		css: '/* Okabe-Ito. Every colour is a token in the scheme\'s entry (builtin-schemes.ts): the seven\n   status fills, the tones, the tags and the text on each. The rules here change shape only,\n   where a token could not express the design (docs/developers/ui/ui-neu-theming.md, section 3.2),\n   and each group says why. Selectors are block classes, published data attributes and real\n   elements; nothing component-local and nothing forced. */\n\n/* Warning, danger and success notices are solid bars with black text. The bar is the status fill\n   of the same colour (yellow, vermilion, green), because the soft tokens stay tints here as in\n   every scheme: components lay their own text over them. The info notice keeps the base stylesheet\'s quiet box. The border keeps the\n   fill colour rather than going transparent so the box keeps its size. Links and buttons inside\n   a bar are black: the link blue fails on every fill. */\n[data-scheme="okabe-ito"] .alert-warning {\n	background: var(--color-status-waiting);\n	color: var(--color-on-status);\n	border-color: var(--color-status-waiting);\n}\n[data-scheme="okabe-ito"] .alert-danger {\n	background: var(--color-status-error);\n	color: var(--color-on-status);\n	border-color: var(--color-status-error);\n}\n[data-scheme="okabe-ito"] .alert-success {\n	background: var(--color-status-success);\n	color: var(--color-on-status);\n	border-color: var(--color-status-success);\n}\n[data-scheme="okabe-ito"] .alert-warning a,\n[data-scheme="okabe-ito"] .alert-danger a,\n[data-scheme="okabe-ito"] .alert-success a {\n	color: var(--color-on-status);\n}\n[data-scheme="okabe-ito"] .alert-warning .btn:not(.btn-danger, .btn-warning),\n[data-scheme="okabe-ito"] .alert-danger .btn:not(.btn-danger, .btn-warning),\n[data-scheme="okabe-ito"] .alert-success .btn:not(.btn-danger, .btn-warning) {\n	color: var(--color-on-status);\n}\n[data-scheme="okabe-ito"] .alert-warning .btn:not(.btn-danger, .btn-warning, .btn-ghost, .btn-link),\n[data-scheme="okabe-ito"] .alert-danger .btn:not(.btn-danger, .btn-warning, .btn-ghost, .btn-link),\n[data-scheme="okabe-ito"] .alert-success .btn:not(.btn-danger, .btn-warning, .btn-ghost, .btn-link) {\n	border-color: var(--color-on-status);\n}\n\n/* The IMDb source pill takes the waiting yellow with the black text badge.css gives it. The tone\n   badges are the bright tone fill with black text, as every solid mark here is, in place of the\n   base sheet\'s soft fill and edge. */\n[data-scheme="okabe-ito"] .badge-imdb {\n	background: var(--color-status-waiting);\n}\n[data-scheme="okabe-ito"] .badge-danger {\n	background: var(--color-danger);\n	color: var(--color-on-danger);\n	box-shadow: none;\n}\n[data-scheme="okabe-ito"] .badge-warning {\n	background: var(--color-warning);\n	color: var(--color-on-warning);\n	box-shadow: none;\n}\n[data-scheme="okabe-ito"] .badge-success {\n	background: var(--color-success);\n	color: var(--color-on-success);\n	box-shadow: none;\n}\n[data-scheme="okabe-ito"] .badge-info {\n	background: var(--color-info);\n	color: var(--color-on-info);\n	box-shadow: none;\n}\n\n/* The small status pill is a slightly stronger tint in light mode (16%): the palette\'s fills are\n   paler than the Default ones, so the 14% tint hardly showed. Dark keeps the base 22%. */\n:root[data-scheme="okabe-ito"]:not(.dark) .badge-status {\n	--badge-status-tint: 16%;\n}\n\n/* A chip is always neutral in this scheme: raised surface, body text, a 1px grey border. The\n   result it reports is carried by the marked dot beside its text, not by a tinted fill. */\n[data-scheme="okabe-ito"] .chip-danger,\n[data-scheme="okabe-ito"] .chip-warning,\n[data-scheme="okabe-ito"] .chip-success,\n[data-scheme="okabe-ito"] .chip-info {\n	background: var(--color-surface-raised);\n	color: var(--color-text);\n	border: 1px solid rgb(209, 213, 219);\n}\n:root[data-scheme="okabe-ito"].dark .chip-danger,\n:root[data-scheme="okabe-ito"].dark .chip-warning,\n:root[data-scheme="okabe-ito"].dark .chip-success,\n:root[data-scheme="okabe-ito"].dark .chip-info {\n	border-color: rgb(75, 85, 99);\n}\n\n/* Tone buttons: raised surface, body text and a 1.5px border in the tone\'s fill colour; hover\n   and pressed fill with the tone and switch the text to black. Disabled, they step aside\n   (:not(:disabled)) so button.css\'s shared quiet look applies: this sheet is unlayered and would\n   otherwise outrank it. */\n[data-scheme="okabe-ito"] .btn-danger:not(:disabled) {\n	background: var(--color-surface-raised);\n	color: var(--color-text);\n	border: 1.5px solid var(--color-danger);\n}\n[data-scheme="okabe-ito"] .btn-danger:not(:disabled):hover,\n[data-scheme="okabe-ito"] .btn-danger:not(:disabled)[aria-pressed="true"] {\n	background: var(--color-danger);\n	color: var(--color-on-tone);\n}\n[data-scheme="okabe-ito"] .btn-warning:not(:disabled) {\n	background: var(--color-surface-raised);\n	color: var(--color-text);\n	border: 1.5px solid var(--color-warning);\n}\n[data-scheme="okabe-ito"] .btn-warning:not(:disabled):hover,\n[data-scheme="okabe-ito"] .btn-warning:not(:disabled)[aria-pressed="true"] {\n	background: var(--color-warning);\n	color: var(--color-on-tone);\n}\n\n/* The Sessions table\'s Type tag is an outline, not a tint: Built-in in the neutral border and\n   secondary text, Custom in the link colour. A tinted Built-in would read as a warning. The\n   doubled prefix outranks the table\'s own scoped tint, whichever sheet loads last. */\n[data-scheme="okabe-ito"][data-scheme] .data-table-tag[data-tone="builtin"] {\n	background: transparent;\n	border: 1px solid var(--color-border-strong);\n	color: var(--color-text-secondary);\n}\n[data-scheme="okabe-ito"][data-scheme] .data-table-tag[data-tone="custom"] {\n	background: transparent;\n	border: 1px solid var(--color-primary-text);\n	color: var(--color-primary-text);\n}\n\n/* The header\'s Auto-Start switch paints its track in the warning yellow while ripping is paused;\n   the white thumb is 1.3:1 on that yellow, so it goes black there. */\n[data-scheme="okabe-ito"][data-scheme] [role="switch"][aria-checked="false"] > .toggle .toggle-thumb {\n	background: var(--color-on-tone);\n}\n\n/* The status dot is a plain 10px dot of pure colour. */\n[data-scheme="okabe-ito"] .status-dot {\n	width: 0.625rem;\n	height: 0.625rem;\n}\n\n/* Stat tiles: the number is body-coloured, with a short bar of the tone\'s fill beside it in\n   place of a coloured number (the bright fills fail as text on a light surface). */\n[data-scheme="okabe-ito"] .stat-danger .stat-value,\n[data-scheme="okabe-ito"] .stat-warning .stat-value,\n[data-scheme="okabe-ito"] .stat-success .stat-value,\n[data-scheme="okabe-ito"] .stat-info .stat-value,\n[data-scheme="okabe-ito"] .stat-processing .stat-value {\n	display: flex;\n	align-items: center;\n	gap: 0.5rem;\n	color: var(--color-text);\n}\n[data-scheme="okabe-ito"] .stat-danger .stat-value::before {\n	background: var(--color-status-error);\n}\n[data-scheme="okabe-ito"] .stat-warning .stat-value::before {\n	background: var(--color-status-waiting);\n}\n[data-scheme="okabe-ito"] .stat-success .stat-value::before {\n	background: var(--color-status-success);\n}\n[data-scheme="okabe-ito"] .stat-info .stat-value::before {\n	background: var(--color-status-scanning);\n}\n[data-scheme="okabe-ito"] .stat-processing .stat-value::before {\n	background: var(--color-status-transcoding);\n}\n\n[data-scheme="okabe-ito"] .stat-danger .stat-value::before,\n[data-scheme="okabe-ito"] .stat-warning .stat-value::before,\n[data-scheme="okabe-ito"] .stat-success .stat-value::before,\n[data-scheme="okabe-ito"] .stat-info .stat-value::before,\n[data-scheme="okabe-ito"] .stat-processing .stat-value::before {\n	content: \'\';\n	width: 0.25rem;\n	height: 1.25rem;\n	border-radius: 2px;\n}\n\n/* The drive card\'s marked state box is a raised box with a 1.5px border in the state colour and\n   body text, not a tinted strip. The doubled [data-scheme] lifts the selector above the\n   component\'s scoped rule (section 1.1). In light mode the yellow box also gets a thin dark outer\n   line: yellow on white is 1.29:1. */\n[data-scheme="okabe-ito"][data-scheme] [data-status-strip][data-marked] {\n	background: var(--color-surface-raised);\n	color: var(--color-text);\n	border: 1.5px solid var(--color-border-strong);\n}\n[data-scheme="okabe-ito"][data-scheme] [data-status-strip][data-marked][data-tone="ok"] {\n	border-color: var(--color-status-success);\n}\n[data-scheme="okabe-ito"][data-scheme] [data-status-strip][data-marked][data-tone="busy"] {\n	border-color: var(--color-status-ripping);\n}\n[data-scheme="okabe-ito"][data-scheme] [data-status-strip][data-marked][data-tone="warning"] {\n	border-color: var(--color-status-waiting);\n}\n[data-scheme="okabe-ito"][data-scheme] [data-status-strip][data-marked][data-tone="danger"] {\n	border-color: var(--color-status-error);\n}\n:root[data-scheme="okabe-ito"]:not(.dark) [data-status-strip][data-marked][data-tone="warning"] {\n	box-shadow: 0 0 0 1px rgb(17, 24, 39);\n}\n\n/* The dashboard\'s stage rail: each step is a plain bar with no animation. The step the job sits\n   on (running, waiting on the operator, or the one it failed at) is a 10px bar; the others are\n   4px. The running step paints its stage colour (--hue, set by the rail on each step); the\n   waiting and failed steps keep the base rule\'s status fill. */\n[data-scheme="okabe-ito"][data-scheme] [data-stage-rail][data-size="sm"] [data-rail-bar] {\n	height: 0.25rem;\n	border-radius: 2px;\n}\n[data-scheme="okabe-ito"][data-scheme] [data-stage-rail][data-size="sm"] :is([data-state="active"], [data-state="attention"], [data-state="failed"]) [data-rail-bar] {\n	height: 0.625rem;\n}\n[data-scheme="okabe-ito"][data-scheme] [data-stage-rail][data-size="sm"] [data-state="active"] [data-rail-bar] {\n	background: var(--hue);\n}\n[data-scheme="okabe-ito"][data-scheme] [data-stage-rail][data-size="sm"] [data-rail-bar] > span {\n	animation: none;\n	width: 100%;\n	background: var(--hue);\n}\n\n/* The job page\'s tile rail: each tile\'s progress is a solid strip of the stage colour along the\n   tile\'s foot, at the progress width, with no ring on the current tile and no breathing\n   animation. The strip keeps the label off the fill: the bright fills fail under body text in\n   dark mode and under black text where the fill stops short. Done and failed tiles are already\n   solid in the base rule, with on-status text. */\n[data-scheme="okabe-ito"][data-scheme] [data-stage-rail][data-size="md"] [data-rail-bar] > span {\n	animation: none;\n	top: auto;\n	height: 0.375rem;\n	border-radius: 0;\n	background: var(--hue);\n}\n[data-scheme="okabe-ito"][data-scheme] [data-stage-rail][data-size="md"] [data-state="active"]::after {\n	box-shadow: none;\n}\n'
	}
];

export const DEFAULT_SCHEME = COLOR_SCHEMES[0];
