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

/** The tokens a template for the media type can use, in the order the
 * chips show them: the keys of its sample, and for an extras template the extra's own title. */
export function mediaTokens(mediaType: MediaType, scope: TemplateScope = 'main'): string[] {
	const tokens = Object.keys(MEDIA_SAMPLE[mediaType] ?? {});
	return scope === 'extra' ? [...tokens, 'extra_title'] : tokens;
}

export function resolveSample(template: string, mediaType: MediaType): string {
	const map = MEDIA_SAMPLE[mediaType] ?? {};
	return template.replace(/\{(\w+)\??\}/g, (m, key) => (key in map ? map[key] : m));
}
