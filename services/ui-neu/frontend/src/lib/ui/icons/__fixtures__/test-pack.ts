import type { IconName } from '../icon-names';
import type { IconPack } from '../icon-pack';
import { MATERIAL_PACK } from '../material-pack';

/** A scheme pack for tests: two icons in the Material draw style. */
export const TEST_PACK: IconPack<IconName> = {
	id: 'test',
	style: MATERIAL_PACK.style,
	icons: {
		check: { outline: '<path d="M1 1"/>' },
		x: { outline: '<path d="M2 2"/>' }
	}
};
