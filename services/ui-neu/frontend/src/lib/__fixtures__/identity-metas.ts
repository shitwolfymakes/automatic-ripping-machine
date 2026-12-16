import type { ConfigFieldMeta } from '$lib/types/api.gen';

/** The Identification metas: arm_common's config_metadata and the disc databases' switches from the
 *  providers' settings (as `expandProviderSettings` builds them). */
const base = { group: 'Identification', tier: 'operator', editable: true } as const;

export const IDENTITY_METAS: ConfigFieldMeta[] = [
	{
		...base,
		key: 'search_provider_movie',
		label: 'Search movies with',
		help: "The service behind the job page's search box for movies.",
		type: 'enum',
		enum_values: ['tmdb', 'omdb'],
		enum_labels: { tmdb: 'TMDb', omdb: 'OMDb' },
		enum_requires: { tmdb: 'provider_settings.tmdb.api_key', omdb: 'provider_settings.omdb.api_key' }
	},
	{
		...base,
		key: 'search_provider_tv',
		label: 'Search TV with',
		help: "The service behind the job page's search box for TV. TVmaze needs no key.",
		type: 'enum',
		enum_values: ['tmdb', 'omdb', 'tvmaze', 'tvdb'],
		enum_labels: { tmdb: 'TMDb', omdb: 'OMDb', tvmaze: 'TVmaze', tvdb: 'TVDB' },
		enum_requires: {
			tmdb: 'provider_settings.tmdb.api_key',
			omdb: 'provider_settings.omdb.api_key',
			tvdb: 'provider_settings.tvdb.api_key'
		}
	},
	{
		...base,
		key: 'search_provider_music',
		label: 'Search music with',
		help: "The service behind the job page's search box for audio CDs.",
		type: 'enum',
		enum_values: ['musicbrainz'],
		enum_labels: { musicbrainz: 'MusicBrainz' }
	},
	{
		...base,
		key: 'provider_settings.thediscdb.enabled',
		label: 'TheDiscDB disc map',
		help: "Matches the disc itself and names its titles before any online lookup. When it matches, it wins over the disc's labels, and ARM confirms the title with the first online source below. Its episode placements beat the TV show sources while it stays first in the TV shows list. Unticking it here switches TheDiscDB off entirely.",
		type: 'bool',
		setup_step: null,
		setup_order: null,
		signup_url: null
	},
	{
		...base,
		key: 'provider_settings.arm_server.enabled',
		label: 'ARM community database (CRC64)',
		help: "Send a DVD's CRC64 fingerprint to the ARM project's community database and take its title when it has one. DVDs only; no key needed.",
		type: 'bool',
		setup_step: null,
		setup_order: null,
		signup_url: null
	},
	{
		...base,
		key: 'movie_sources',
		label: 'Movie sources',
		help: 'Tried top to bottom when a disc looks like a movie. ARM stops at the first confident match.',
		type: 'ranked',
		enum_values: ['tmdb', 'omdb'],
		enum_labels: { tmdb: 'TMDb', omdb: 'OMDb' },
		enum_requires: { tmdb: 'provider_settings.tmdb.api_key', omdb: 'provider_settings.omdb.api_key' }
	},
	{
		...base,
		key: 'episode_sources',
		label: 'Episode sources',
		help: "This ranking decides who places a TV disc's episodes, and online lookup tries the shows top to bottom. With TheDiscDB first, an exact disc match wins. Unticking TheDiscDB here stops only its episode placements; the TheDiscDB checkbox under Disc database switches it off entirely. TVmaze needs no key.",
		type: 'ranked',
		enum_values: ['thediscdb', 'tmdb', 'tvmaze', 'tvdb'],
		enum_labels: { thediscdb: 'TheDiscDB', tmdb: 'TMDb', tvmaze: 'TVmaze', tvdb: 'TVDB' },
		enum_requires: { tmdb: 'provider_settings.tmdb.api_key', tvdb: 'provider_settings.tvdb.api_key' }
	},
	{
		...base,
		key: 'music_sources',
		label: 'Music sources',
		help: "Tried top to bottom for audio CDs, matched by the disc's track layout. MusicBrainz needs no key.",
		type: 'ranked',
		enum_values: ['musicbrainz'],
		enum_labels: { musicbrainz: 'MusicBrainz' }
	},
	{
		...base,
		key: 'episode_match_tolerance_seconds',
		label: 'Match tolerance (seconds)',
		help: "The most a track's runtime may differ from an episode's and still match. ARM narrows this to a tenth of the episode's runtime, at least 60 seconds. 1 to 1800, default 300.",
		type: 'int'
	},
	{
		...base,
		key: 'movie_auto_apply',
		label: 'Apply confident movie matches',
		help: 'When off, a movie match waits on the job page for you to confirm it and the disc is held with no countdown. Ripping › Review first still holds every disc.',
		type: 'bool'
	},
	{
		...base,
		key: 'episode_auto_apply',
		label: 'Apply confident matches',
		help: 'When off, a TV show match and every episode match are kept as suggestions to confirm on the job page; the disc is held with no countdown. Ripping › Review first still holds every disc.',
		type: 'bool'
	},
	{
		...base,
		key: 'tv_auto_apply',
		label: 'Apply confident TV show matches',
		help: 'When off, a TV show match waits on the job page for you to confirm it and the disc is held with no countdown. Ripping › Review first still holds every disc.',
		type: 'bool'
	},
	{
		...base,
		key: 'movie_auto_pick_best',
		label: 'Pick the best close movie match',
		help: "When several movie titles fit a disc closely, apply the top one instead of waiting for you to choose. ARM still holds the disc when the top two score the same or the top title does not fit the disc's name well. Needs Apply confident movie matches on.",
		type: 'bool'
	},
	{
		...base,
		key: 'tv_auto_pick_best',
		label: 'Pick the best close TV match',
		help: "When several TV titles fit a disc closely, apply the top one instead of waiting for you to choose. ARM still holds the disc when the top two score the same or the top title does not fit the disc's name well. Needs Apply confident matches on.",
		type: 'bool'
	},
	{
		...base,
		key: 'music_auto_apply',
		label: 'Apply confident music matches',
		help: 'When off, an audio CD match waits on the job page for you to confirm it and the disc is held with no countdown. Ripping › Review first still holds every disc.',
		type: 'bool'
	},
	{
		...base,
		key: 'disc_hint_sources',
		label: 'Read season and disc number from',
		help: 'Read from the disc in this order, before ARM identifies it.',
		type: 'ranked',
		enum_values: ['bd_title', 'iso_name', 'label'],
		enum_labels: { bd_title: 'Blu-ray disc title', iso_name: 'ISO file name', label: 'Disc volume label' }
	}
];

/** The backend defaults: every switch on, every list in its default order. */
export const IDENTITY_DEFAULTS: Record<string, unknown> = {
	search_provider_movie: 'tmdb',
	search_provider_tv: 'tvmaze',
	search_provider_music: 'musicbrainz',
	'provider_settings.thediscdb.enabled': true,
	'provider_settings.arm_server.enabled': true,
	movie_sources: ['tmdb', 'omdb'],
	episode_sources: ['thediscdb', 'tmdb', 'tvmaze', 'tvdb'],
	music_sources: ['musicbrainz'],
	episode_match_tolerance_seconds: 300,
	movie_auto_apply: true,
	episode_auto_apply: true,
	tv_auto_apply: true,
	movie_auto_pick_best: false,
	tv_auto_pick_best: false,
	music_auto_apply: true,
	disc_hint_sources: ['bd_title', 'iso_name', 'label']
};
