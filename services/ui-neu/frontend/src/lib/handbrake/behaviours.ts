// The "Automatic changes" selects of the transcode preset editor: the same
// choices as Settings > Transcoding, each with Inherit first. Pure functions.

import type { SettingsGroup } from '$lib/types/api.gen';
import type { DraftBehaviours } from './draft';

export type BehaviourKey = 'deinterlace' | 'hw_decode' | 'ten_bit' | 'language_lists';

export interface BehaviourOption {
	/** The stored value; '' is Inherit (saved as null). */
	value: string;
	label: string;
}

export interface BehaviourSelect {
	key: BehaviourKey;
	/** The Settings > Transcoding key the select inherits from (and whose help it shows). */
	configKey: string;
	label: string;
	options: BehaviourOption[];
}

const INHERIT = 'Inherit';

const SELECTS: { key: BehaviourKey; configKey: string; label: string; values: string[] }[] = [
	{ key: 'deinterlace', configKey: 'transcode_deinterlace', label: 'Deinterlacing', values: ['auto', 'always', 'off'] },
	{ key: 'hw_decode', configKey: 'transcode_hw_decode', label: 'Hardware decoding', values: ['auto', 'off'] },
	{
		key: 'ten_bit',
		configKey: 'transcode_ten_bit',
		label: '10-bit on a GPU without 10-bit',
		values: ['allow_8bit', 'require_10bit']
	},
	{ key: 'language_lists', configKey: 'transcode_language_lists', label: 'Language lists', values: ['fill', 'leave'] }
];

/** The labels of the behaviours left on Inherit. */
export function inheritedLabels(behaviours: DraftBehaviours): string[] {
	return SELECTS.filter(({ key }) => behaviours[key] === null).map(({ label }) => label);
}

/** One select per behaviour. Labels come from the config metadata; the first option is
 *  Inherit, named after the current global value. */
export function behaviourSelects(group: SettingsGroup | undefined, config: Record<string, unknown>): BehaviourSelect[] {
	return SELECTS.map(({ key, configKey, label, values }) => {
		const meta = group?.fields.find((f) => f.key === configKey);
		const labelOf = (v: string) => meta?.enum_labels?.[v] ?? v;
		const global = config[configKey];
		const inherit = meta && typeof global === 'string' ? `${INHERIT} (${labelOf(global)})` : INHERIT;
		return {
			key,
			configKey,
			label: meta?.label ?? label,
			options: [
				{ value: '', label: inherit },
				...(meta?.enum_values ?? values).map((v) => ({ value: v, label: labelOf(v) }))
			]
		};
	});
}
