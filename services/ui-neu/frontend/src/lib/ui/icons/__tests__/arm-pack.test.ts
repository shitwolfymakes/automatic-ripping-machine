import { describe, it, expect } from 'vitest';
import { ARM_PACK } from '../arm-pack';
import { DISC_LETTER_PATHS } from '../disc-letters.gen';

const OWN_NAMES = [
	'disc-bd',
	'disc-cd',
	'disc-data',
	'disc-dvd',
	'disc-image',
	'disc-uhd',
	'disc-unknown',
	'gpu-card',
	'optical-drive',
	'queue',
	'rip',
	'transcode'
];

describe('ARM_PACK', () => {
	it('strokes 1.5px square and mitre on a 24 grid', () => {
		expect(ARM_PACK.style).toEqual({
			viewBox: '0 0 24 24',
			fill: 'none',
			stroke: { width: 1.5, linecap: 'square', linejoin: 'miter' }
		});
	});

	it('draws exactly the twelve names of our own', () => {
		expect(Object.keys(ARM_PACK.icons).sort()).toEqual(OWN_NAMES);
	});

	it('draws each as inner markup with no svg wrapper and no live text', () => {
		for (const drawing of Object.values(ARM_PACK.icons)) {
			expect(drawing.outline.length).toBeGreaterThan(0);
			expect(drawing.outline).not.toContain('<svg');
			expect(drawing.outline).not.toContain('<text');
		}
	});

	it('letters the discs with the converted paths', () => {
		expect(ARM_PACK.icons['disc-cd']?.outline).toContain(DISC_LETTER_PATHS.CD);
		expect(ARM_PACK.icons['disc-data']?.outline).toContain(DISC_LETTER_PATHS.DATA);
		expect(ARM_PACK.icons['disc-unknown']?.outline).toContain(DISC_LETTER_PATHS['?']);
	});

	it('dashes the rim of the unknown disc', () => {
		expect(ARM_PACK.icons['disc-unknown']?.outline).toContain('stroke-dasharray="2.2 2.2"');
	});
});
