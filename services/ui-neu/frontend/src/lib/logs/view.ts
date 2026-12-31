// Pure helpers for the LogView log terminal.
import type { LogEntry } from '$lib/api/logs';
import { entryGroup, serviceLabel, type LogService } from '$lib/logs/service';
import { plural } from '$lib/utils/plural';

/** A level filter: one level and every higher one, or every line. */
export type LogLevelFilter = 'all' | 'critical' | 'error' | 'warning' | 'info' | 'debug';
/** A service filter: one service group, or every line. */
export type LogServiceFilter = 'all' | LogService;
/** What LogView's toolbar filters by. An empty query matches every line. */
export interface LogFilter {
	service: LogServiceFilter;
	level: LogLevelFilter;
	query: string;
	matchCase: boolean;
}

// A Map, not an object literal, so inherited keys such as 'constructor' rank
// as unknown.
const LEVEL_RANK = new Map<string, number>([
	['debug', 0],
	['info', 1],
	['warning', 2],
	['error', 3],
	['critical', 4]
]);
const DEFAULT_RANK = 1;

// A level the filter does not know (or a missing one) ranks as info.
function levelRank(level: string | null | undefined): number {
	return LEVEL_RANK.get((level ?? '').toLowerCase()) ?? DEFAULT_RANK;
}

function passesLevel(entry: LogEntry, level: LogLevelFilter): boolean {
	return level === 'all' || levelRank(entry.level) >= levelRank(level);
}

function matchesSearch(entry: LogEntry, query: string, matchCase: boolean): boolean {
	if (!query) return true;
	const hay = [entry.msg, entry.event, entry.logger].filter(Boolean).join(' ');
	return matchCase ? hay.includes(query) : hay.toLowerCase().includes(query.toLowerCase());
}

/** The entries that pass the service, level and text filters, in order. */
export function filterEntries(entries: LogEntry[], filter: LogFilter): LogEntry[] {
	return entries.filter((e) => {
		if (filter.service !== 'all' && entryGroup(e) !== filter.service) return false;
		if (!passesLevel(e, filter.level)) return false;
		if (!matchesSearch(e, filter.query, filter.matchCase)) return false;
		return true;
	});
}

/** "N lines", or "N lines, M shown" once a filter or a folded group hides some. */
export function countLabel(shown: number, total: number): string {
	const lines = `${total} ${plural(total, 'line')}`;
	return shown !== total ? `${lines}, ${shown} shown` : lines;
}

/** "1 match", or "N matches". */
export function matchLabel(count: number): string {
	return `${count} ${plural(count, 'match', 'matches')}`;
}

/** "Following", "Paused", or "Paused | N new line(s)". */
export function followLabel(following: boolean, waiting: number): string {
	return following ? 'Following' : waiting === 0 ? 'Paused' : `Paused | ${waiting} new ${plural(waiting, 'line')}`;
}

/** What a log line's `data-tone` can be: a tone, or null for none. */
type LogTone = 'warning' | 'danger' | 'debug' | null;

// The three service chips read the terminal tag roles (tokens.css), which
// follow the mode: soft tints in light mode, tints mixed towards the ink on
// the dark well. Other is a tint of the ink under the dim text, which follows
// the mode through the ink.
const CHIP_COLOURS: Record<LogService, { background: string; text: string }> = {
	backend: { background: 'var(--color-terminal-tag-backend)', text: 'var(--color-on-terminal-tag-backend)' },
	ripper: { background: 'var(--color-terminal-tag-ripper)', text: 'var(--color-on-terminal-tag-ripper)' },
	transcode: { background: 'var(--color-terminal-tag-transcode)', text: 'var(--color-on-terminal-tag-transcode)' },
	other: {
		background: 'color-mix(in srgb, var(--color-terminal-ink) 10%, transparent)',
		text: 'var(--color-terminal-dim)'
	}
};

/** The service chip's background colour. */
export function chipBackground(service: LogService): string {
	return CHIP_COLOURS[service].background;
}

/** The chip's text colour, the partner of `chipBackground`. */
export function chipText(service: LogService): string {
	return CHIP_COLOURS[service].text;
}

// A Map, not an object literal: a plain object would also answer inherited
// keys such as 'constructor'.
const LEVEL_TONES = new Map<string, LogTone>([
	['warning', 'warning'],
	['error', 'danger'],
	['critical', 'danger'],
	['debug', 'debug']
]);

/**
 * A line's `data-tone` from its level, matched case-insensitively; null for
 * none.
 */
export function levelTone(level: string): LogTone {
	return LEVEL_TONES.get((level ?? '').toLowerCase()) ?? null;
}

/** The level column's text: the five known levels abbreviated to fit a fixed column; blank for any other. */
const LEVEL_TAGS = new Map<string, string>([
	['debug', 'DEBUG'],
	['info', 'INFO'],
	['warning', 'WARN'],
	['error', 'ERROR'],
	['critical', 'CRIT']
]);

/** The level column's tag for a line; '' leaves the column empty. */
export function levelTag(level: string): string {
	return LEVEL_TAGS.get((level ?? '').toLowerCase()) ?? '';
}

/** The entry's timestamp as a Date, or null when it is missing or does not parse. */
function entryDate(entry: LogEntry): Date | null {
	if (!entry.ts) return null;
	const d = new Date(entry.ts);
	return Number.isNaN(d.getTime()) ? null : d;
}

// One formatter each, built once: the viewer rebuilds its rows on every live
// line, and a formatter per call is the cost that shows at the line cap.
const TIME_FORMAT = new Intl.DateTimeFormat([], {
	hour: 'numeric',
	minute: 'numeric',
	second: 'numeric',
	hour12: false
});
const DAY_FORMAT = new Intl.DateTimeFormat(undefined, {
	weekday: 'short',
	day: 'numeric',
	month: 'short',
	year: 'numeric'
});

/** The entry's local time with no AM or PM; '' when the timestamp is missing or does not parse. */
export function entryTimeLabel(entry: LogEntry): string {
	const d = entryDate(entry);
	return d ? TIME_FORMAT.format(d) : '';
}

/** The day divider's text, in the viewer's locale: short weekday, day, short month and year. */
export function dayLabel(entry: LogEntry): string {
	const d = entryDate(entry);
	return d ? DAY_FORMAT.format(d) : '';
}

/** The accessible name of a folded group's count pill. */
export function repeatsLabel(count: number, collapsed: boolean): string {
	return `${count} repeats, ${collapsed ? 'expand' : 'collapse'}`;
}

/** The entry's local calendar date as YYYY-MM-DD, for the copied text. */
function isoDate(d: Date): string {
	const pad = (n: number) => String(n).padStart(2, '0');
	return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** The copied line's stamp: local date and time, so a copy spanning days keeps the days apart. */
function entryStamp(entry: LogEntry): string {
	const d = entryDate(entry);
	return d ? `${isoDate(d)} ${TIME_FORMAT.format(d)}` : '';
}

/**
 * The plain text Copy writes: one "<time> [<service>] <msg>" line per
 * entry.
 */
export function formatCopyText(entries: LogEntry[]): string {
	return entries.map((e) => `${entryStamp(e)} [${serviceLabel(entryGroup(e))}] ${e.msg}`).join('\n');
}
