import { describe, it, expect } from 'vitest';
import { posterSrc } from '../poster';

describe('posterSrc', () => {
	it('returns relative path unchanged', () => {
		expect(posterSrc('/images/poster.jpg')).toBe('/images/poster.jpg');
	});

	it('proxies https URL through backend', () => {
		const url = 'https://m.media-amazon.com/images/poster.jpg';
		expect(posterSrc(url)).toBe(`/api/images/proxy?url=${encodeURIComponent(url)}`);
	});

	it('proxies http URL through backend', () => {
		const url = 'http://image.tmdb.org/t/p/w500/poster.jpg';
		expect(posterSrc(url)).toBe(`/api/images/proxy?url=${encodeURIComponent(url)}`);
	});

	it('returns path-only strings unchanged', () => {
		expect(posterSrc('poster.jpg')).toBe('poster.jpg');
	});
});
