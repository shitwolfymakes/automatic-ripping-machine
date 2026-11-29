import type { MediaType, TemplatePreviewRequest } from '$lib/types/api.gen';

/** Which template a token set is for: the main-feature one, or one of a movie session's extras templates. */
export type TemplateScope = NonNullable<TemplatePreviewRequest['scope']>;

export const MEDIA_SAMPLE: Record<MediaType, Record<string, string>> = {
	movie: {
		title: 'Fight Club',
		year: '1999',
		edition: "Director's Cut",
		plex_edition: "{edition-Director's Cut}",
		track: '01',
		duration_human: '2h 19m',
		transcode_slug: 'h265',
		ext: 'mkv'
	},
	tv: {
		show: 'Breaking Bad',
		year: '2008',
		season: '01',
		disc: '1',
		track: '03',
		episode: '03',
		episode_title: 'Bag',
		duration_human: '47m',
		transcode_slug: 'h265',
		ext: 'mkv'
	},
	music: {
		artist: 'Radiohead',
		album: 'OK Computer',
		disc: '1',
		track: '06',
		track_title: 'Karma Police',
		transcode_slug: 'flac',
		ext: 'flac'
	},
	data: { title: 'Install Disc' },
	iso: { title: 'The Matrix', year: '1999', ext: 'iso' }
};

/** An extras template's sample values: the movie's, plus the extra's own title. */
export const EXTRA_SAMPLE: Record<string, string> = { ...MEDIA_SAMPLE.movie, extra_title: 'Theatrical Trailer' };

/** The tokens a template for the media type can use, in the order the
 * chips show them: the keys of its sample. */
export function mediaTokens(mediaType: MediaType, scope: TemplateScope = 'main'): string[] {
	return Object.keys(scope === 'extra' ? EXTRA_SAMPLE : (MEDIA_SAMPLE[mediaType] ?? {}));
}

export function resolveSample(template: string, mediaType: MediaType): string {
	const map = MEDIA_SAMPLE[mediaType] ?? {};
	return template.replace(/\{(\w+)\??\}/g, (m, key) => (key in map ? map[key] : m));
}
