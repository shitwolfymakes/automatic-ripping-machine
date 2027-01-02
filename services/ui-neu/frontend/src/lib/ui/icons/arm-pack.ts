// Our own pack: the twelve icons Material Symbols has no drawing for, or only a
// misleading one. Drawn on a 24 grid with 1.5px square-capped, mitred strokes;
// the drawings come from the theme canvas board "Icons: our own set".
import { DISC_LETTER_PATHS, type DiscLetters } from './disc-letters.gen';
import type { IconName } from './icon-names';
import type { IconPack } from './icon-pack';

/** A disc seen flat, with its format lettered underneath; for 24px and up. */
function letteredDisc(letters: DiscLetters, rim = ''): string {
	return (
		`<circle cx="12" cy="8.5" r="7"${rim}/><circle cx="12" cy="8.5" r="2"/>` +
		`<path d="${DISC_LETTER_PATHS[letters]}" fill="currentColor" stroke="none"/>`
	);
}

const DASHED_RIM = ' stroke-dasharray="2.2 2.2" stroke-linecap="butt"';

export const ARM_PACK: IconPack<IconName> = {
	id: 'arm',
	style: { viewBox: '0 0 24 24', fill: 'none', stroke: { width: 1.5, linecap: 'square', linejoin: 'miter' } },
	icons: {
		rip: {
			outline:
				'<path d="M17.72 10.9A7.5 7.5 0 1 0 10.9 17.72"/><circle cx="10.25" cy="10.25" r="2"/>' +
				'<path d="M10.25 5.75a4.5 4.5 0 0 1 4.5 4.5" stroke-linecap="butt"/><path d="M17.25 13.25V20.5"/>' +
				'<path d="M13.9 17.6l3.35 3.5 3.35-3.5"/>'
		},
		'optical-drive': {
			outline:
				'<g transform="translate(0 1.5)"><path d="M7 3h10l3.75 4.5H3.25Z" stroke-linejoin="round"/>' +
				'<path d="M3.25 7.5v5h2.9M20.75 7.5v5h-2.9" stroke-linejoin="round"/><path d="M6 10.25h12"/>' +
				'<path d="M8.54 10.25A6 4.1 0 1 0 15.46 10.25"/><ellipse cx="12" cy="13.9" rx="1.5" ry="1"/></g>'
		},
		'disc-image': {
			outline:
				'<path d="M6 2.75h8l5 5V20a1.25 1.25 0 0 1-1.25 1.25H6A1.25 1.25 0 0 1 4.75 20V4A1.25 1.25 0 0 1 6 2.75Z"/>' +
				'<path d="M13.75 3v5h5"/><circle cx="11.9" cy="14.6" r="4.25"/><circle cx="11.9" cy="14.6" r="1.2"/>'
		},
		'gpu-card': {
			outline:
				'<path d="M1 2.75h1.75"/><path d="M2.75 2.75V21.5"/>' +
				'<path d="M2.75 6.75H22A1.25 1.25 0 0 1 23.25 8v8.5A1.25 1.25 0 0 1 22 17.75H2.75"/>' +
				'<circle cx="8.75" cy="12.25" r="3.25"/><circle cx="17.25" cy="12.25" r="3.25"/>' +
				'<path d="M5.5 17.75v2.5H10v-2.5" stroke-width="1"/><path d="M11.75 17.75v2.5h5.5v-2.5" stroke-width="1"/>'
		},
		transcode: {
			outline:
				'<rect x="7" y="8" width="10" height="8" rx="1.25"/><path d="M10.75 10.25v3.5l3-1.75Z" fill="currentColor"/>' +
				'<path d="M3.75 9.5A8.6 8.6 0 0 1 18.5 5"/><path d="M18.75 1.75V5.25h-3.5"/>' +
				'<path d="M20.25 14.5A8.6 8.6 0 0 1 5.5 19"/><path d="M5.25 22.25V18.75h3.5"/>'
		},
		queue: {
			outline:
				'<rect x="3.75" y="12.5" width="16.5" height="8" rx="1.25"/><path d="M6 9.25h12"/><path d="M8.25 6h7.5"/>'
		},
		'disc-cd': { outline: letteredDisc('CD') },
		'disc-dvd': { outline: letteredDisc('DVD') },
		'disc-bd': { outline: letteredDisc('BD') },
		'disc-uhd': { outline: letteredDisc('UHD') },
		'disc-data': { outline: letteredDisc('DATA') },
		'disc-unknown': { outline: letteredDisc('?', DASHED_RIM) }
	}
};
