// Codes and English names from HandBrake 1.11.1 libhb/lang.c. `code` is the table's ISO 639-2 (T) code, the only
// form HandBrake matches; `alias` is the ISO 639-2/B code the picker accepts and maps to `code` when that differs.
// The backend (arm_common.languages) applies the same mapping to lists saved through the API.
export interface Language {
	code: string;
	name: string;
	alias?: string;
}

export interface Choice {
	value: string;
	label: string;
	alias?: string;
}

const ANY_CHOICE: Choice = { value: 'any', label: 'Any language' };

export const LANGUAGES: readonly Language[] = [
	{ code: 'und', name: 'Unknown' },
	{ code: 'aar', name: 'Afar' },
	{ code: 'abk', name: 'Abkhaz' },
	{ code: 'afr', name: 'Afrikaans' },
	{ code: 'aka', name: 'Akan' },
	{ code: 'sqi', name: 'Albanian', alias: 'alb' },
	{ code: 'amh', name: 'Amharic' },
	{ code: 'ara', name: 'Arabic' },
	{ code: 'arg', name: 'Aragonese' },
	{ code: 'hye', name: 'Armenian', alias: 'arm' },
	{ code: 'asm', name: 'Assamese' },
	{ code: 'ava', name: 'Avar' },
	{ code: 'ave', name: 'Avestan' },
	{ code: 'aym', name: 'Aymara' },
	{ code: 'aze', name: 'Azerbaijani' },
	{ code: 'bak', name: 'Bashkir' },
	{ code: 'bam', name: 'Bambara' },
	{ code: 'eus', name: 'Basque', alias: 'baq' },
	{ code: 'bel', name: 'Belarusian' },
	{ code: 'ben', name: 'Bengali' },
	{ code: 'bih', name: 'Bihari' },
	{ code: 'bis', name: 'Bislama' },
	{ code: 'bos', name: 'Bosnian' },
	{ code: 'bre', name: 'Breton' },
	{ code: 'bul', name: 'Bulgarian' },
	{ code: 'mya', name: 'Burmese', alias: 'bur' },
	{ code: 'cat', name: 'Catalan' },
	{ code: 'cha', name: 'Chamorro' },
	{ code: 'che', name: 'Chechen' },
	{ code: 'zho', name: 'Chinese', alias: 'chi' },
	{ code: 'chu', name: 'Church Slavonic' },
	{ code: 'chv', name: 'Chuvash' },
	{ code: 'cor', name: 'Cornish' },
	{ code: 'cos', name: 'Corsican' },
	{ code: 'cre', name: 'Cree' },
	{ code: 'hrv', name: 'Croatian', alias: 'scr' },
	{ code: 'ces', name: 'Czech', alias: 'cze' },
	{ code: 'dan', name: 'Danish' },
	{ code: 'div', name: 'Divehi' },
	{ code: 'nld', name: 'Dutch', alias: 'dut' },
	{ code: 'dzo', name: 'Dzongkha' },
	{ code: 'eng', name: 'English' },
	{ code: 'epo', name: 'Esperanto' },
	{ code: 'est', name: 'Estonian' },
	{ code: 'ewe', name: 'Ewe' },
	{ code: 'fao', name: 'Faroese' },
	{ code: 'fij', name: 'Fijian' },
	{ code: 'fin', name: 'Finnish' },
	{ code: 'fra', name: 'French', alias: 'fre' },
	{ code: 'fil', name: 'Filipino' },
	{ code: 'fry', name: 'Western Frisian' },
	{ code: 'ful', name: 'Fulah' },
	{ code: 'kat', name: 'Georgian', alias: 'geo' },
	{ code: 'deu', name: 'German', alias: 'ger' },
	{ code: 'gla', name: 'Gaelic (Scots)' },
	{ code: 'glg', name: 'Galician' },
	{ code: 'glv', name: 'Manx' },
	{ code: 'ell', name: 'Greek, Modern', alias: 'gre' },
	{ code: 'kal', name: 'Greenlandic' },
	{ code: 'grn', name: 'Guarani' },
	{ code: 'guj', name: 'Gujarati' },
	{ code: 'hat', name: 'Haitian' },
	{ code: 'hau', name: 'Hausa' },
	{ code: 'heb', name: 'Hebrew' },
	{ code: 'her', name: 'Herero' },
	{ code: 'hin', name: 'Hindi' },
	{ code: 'hmo', name: 'Hiri Motu' },
	{ code: 'hun', name: 'Hungarian' },
	{ code: 'ibo', name: 'Igbo' },
	{ code: 'isl', name: 'Icelandic', alias: 'ice' },
	{ code: 'ido', name: 'Ido' },
	{ code: 'iku', name: 'Inuktitut' },
	{ code: 'ile', name: 'Interlingue' },
	{ code: 'ina', name: 'Interlingua' },
	{ code: 'ind', name: 'Indonesian' },
	{ code: 'ipk', name: 'Inupiaq' },
	{ code: 'gle', name: 'Irish' },
	{ code: 'ita', name: 'Italian' },
	{ code: 'jav', name: 'Javanese' },
	{ code: 'jpn', name: 'Japanese' },
	{ code: 'kan', name: 'Kannada' },
	{ code: 'kas', name: 'Kashmiri' },
	{ code: 'kau', name: 'Kanuri' },
	{ code: 'kaz', name: 'Kazakh' },
	{ code: 'khm', name: 'Central Khmer' },
	{ code: 'kik', name: 'Kikuyu' },
	{ code: 'kin', name: 'Kinyarwanda' },
	{ code: 'kir', name: 'Kirghiz' },
	{ code: 'kom', name: 'Komi' },
	{ code: 'kon', name: 'Kongo' },
	{ code: 'kor', name: 'Korean' },
	{ code: 'kua', name: 'Kuanyama' },
	{ code: 'kur', name: 'Kurdish' },
	{ code: 'lao', name: 'Lao' },
	{ code: 'lat', name: 'Latin' },
	{ code: 'lav', name: 'Latvian' },
	{ code: 'lim', name: 'Limburgish' },
	{ code: 'lin', name: 'Lingala' },
	{ code: 'lit', name: 'Lithuanian' },
	{ code: 'ltz', name: 'Luxembourgish' },
	{ code: 'lub', name: 'Luba-Katanga' },
	{ code: 'lug', name: 'Ganda' },
	{ code: 'mkd', name: 'Macedonian', alias: 'mac' },
	{ code: 'mah', name: 'Marshallese' },
	{ code: 'mal', name: 'Malayalam' },
	{ code: 'mri', name: 'Maori', alias: 'mao' },
	{ code: 'mar', name: 'Marathi' },
	{ code: 'msa', name: 'Malay', alias: 'may' },
	{ code: 'mlg', name: 'Malagasy' },
	{ code: 'mlt', name: 'Maltese' },
	{ code: 'mol', name: 'Moldavian' },
	{ code: 'mon', name: 'Mongolian' },
	{ code: 'nau', name: 'Nauruan' },
	{ code: 'nav', name: 'Navajo' },
	{ code: 'nbl', name: 'Ndebele, South' },
	{ code: 'nde', name: 'Ndebele, North' },
	{ code: 'ndo', name: 'Ndonga' },
	{ code: 'nep', name: 'Nepali' },
	{ code: 'nno', name: 'Norwegian Nynorsk' },
	{ code: 'nob', name: 'Norwegian Bokmål' },
	{ code: 'nor', name: 'Norwegian' },
	{ code: 'iii', name: 'Nuosu' },
	{ code: 'nya', name: 'Chewa' },
	{ code: 'oci', name: 'Occitan (post 1500); Provençal' },
	{ code: 'oji', name: 'Ojibwe' },
	{ code: 'ori', name: 'Oriya' },
	{ code: 'orm', name: 'Oromo' },
	{ code: 'oss', name: 'Ossetian; Ossetic' },
	{ code: 'fas', name: 'Persian', alias: 'per' },
	{ code: 'pli', name: 'Pali' },
	{ code: 'pol', name: 'Polish' },
	{ code: 'por', name: 'Portuguese' },
	{ code: 'pan', name: 'Punjabi' },
	{ code: 'pus', name: 'Pashto' },
	{ code: 'que', name: 'Quechua' },
	{ code: 'ron', name: 'Romanian', alias: 'rum' },
	{ code: 'roh', name: 'Romansh' },
	{ code: 'run', name: 'Rundi' },
	{ code: 'rus', name: 'Russian' },
	{ code: 'smo', name: 'Samoan' },
	{ code: 'sag', name: 'Sango' },
	{ code: 'san', name: 'Sanskrit' },
	{ code: 'srd', name: 'Sardinian' },
	{ code: 'srp', name: 'Serbian', alias: 'scc' },
	{ code: 'sin', name: 'Sinhala' },
	{ code: 'slk', name: 'Slovak', alias: 'slo' },
	{ code: 'slv', name: 'Slovenian' },
	{ code: 'sme', name: 'Northern Sami' },
	{ code: 'sna', name: 'Shona' },
	{ code: 'snd', name: 'Sindhi' },
	{ code: 'som', name: 'Somali' },
	{ code: 'sot', name: 'Sotho, Southern' },
	{ code: 'spa', name: 'Spanish' },
	{ code: 'ssw', name: 'Swati' },
	{ code: 'sun', name: 'Sundanese' },
	{ code: 'swa', name: 'Swahili' },
	{ code: 'swe', name: 'Swedish' },
	{ code: 'tah', name: 'Tahitian' },
	{ code: 'tgk', name: 'Tajik' },
	{ code: 'tam', name: 'Tamil' },
	{ code: 'tat', name: 'Tatar' },
	{ code: 'tel', name: 'Telugu' },
	{ code: 'tgl', name: 'Tagalog' },
	{ code: 'tha', name: 'Thai' },
	{ code: 'bod', name: 'Tibetan', alias: 'tib' },
	{ code: 'tir', name: 'Tigrinya' },
	{ code: 'ton', name: 'Tonga (Tonga Islands)' },
	{ code: 'tsn', name: 'Tswana' },
	{ code: 'tso', name: 'Tsonga' },
	{ code: 'tuk', name: 'Turkmen' },
	{ code: 'tur', name: 'Turkish' },
	{ code: 'twi', name: 'Twi' },
	{ code: 'ukr', name: 'Ukrainian' },
	{ code: 'urd', name: 'Urdu' },
	{ code: 'uig', name: 'Uyghur' },
	{ code: 'uzb', name: 'Uzbek' },
	{ code: 'ven', name: 'Venda' },
	{ code: 'vie', name: 'Vietnamese' },
	{ code: 'vol', name: 'Volapük' },
	{ code: 'cym', name: 'Welsh', alias: 'wel' },
	{ code: 'wln', name: 'Walloon' },
	{ code: 'wol', name: 'Wolof' },
	{ code: 'xho', name: 'Xhosa' },
	{ code: 'yid', name: 'Yiddish' },
	{ code: 'yor', name: 'Yoruba' },
	{ code: 'zha', name: 'Zhuang' },
	{ code: 'zul', name: 'Zulu' }
];

const LANGUAGE_CHOICES: readonly Choice[] = LANGUAGES.map((l) => ({
	value: l.code,
	label: `${l.name} (${l.code})`,
	alias: l.alias
}));

// The language choices without `any`, for a plain list of preferred languages.
export function languageListChoices(): Choice[] {
	return [...LANGUAGE_CHOICES];
}

// The picker's choices for a language list key; `any` is offered for audio only. Null for every other key.
export function languageChoices(keyName: string): Choice[] | null {
	if (keyName === 'AudioLanguageList') return [ANY_CHOICE, ...LANGUAGE_CHOICES];
	if (keyName === 'SubtitleLanguageList') return [...LANGUAGE_CHOICES];
	return null;
}

// The choice a typed or picked text names: its label, its value, its alias or its language name, ignoring case.
export function findChoice(choices: readonly Choice[], text: string): Choice | undefined {
	const wanted = text.trim().toLowerCase();
	return choices.find(
		(c) =>
			c.label.toLowerCase() === wanted ||
			c.value === wanted ||
			c.alias === wanted ||
			c.label.toLowerCase().startsWith(`${wanted} (`)
	);
}

// A stored value as the choice's own code (a B alias becomes its T code); a value no choice carries stays as it is.
export function canonicalValue(choices: readonly Choice[] | null | undefined, value: string): string {
	return choices?.find((c) => c.value === value || c.alias === value)?.value ?? value;
}

// A chip's text: the choice label, or the raw value when no choice carries it.
export function choiceLabel(choices: readonly Choice[] | null | undefined, value: string): string {
	return choices?.find((c) => c.value === canonicalValue(choices, value))?.label ?? value;
}

// The choices no stored value (by code or alias) already names.
export function unchosenChoices(choices: readonly Choice[], values: readonly string[]): Choice[] {
	const chosen = new Set(values.map((v) => canonicalValue(choices, v)));
	return choices.filter((c) => !chosen.has(c.value));
}
