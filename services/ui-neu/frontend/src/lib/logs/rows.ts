// The log viewer's rows: the filtered entries laid out with a day divider
// wherever the calendar date changes, and adjacent repeats (same source,
// level and message) folded into their first line with a count. Filters and
// search run on the entries before this, so a folded group is a group of
// lines that all passed.
import type { LogEntry } from '$lib/api/logs';
import { entryGroup } from '$lib/logs/service';
import { dayLabel, entryTimeLabel } from '$lib/logs/view';

export interface DayRow {
	kind: 'day';
	/** The divider's text; also its key. */
	label: string;
}

export interface LineRow {
	kind: 'line';
	entry: LogEntry;
	/** The entry's index in the filtered list, as a string: the row key and the group id the expanded set holds. */
	key: string;
	/** Lines in the group this row opens, 1 for a line on its own. */
	count: number;
	/** The last line's time, for a group of more than one; '' otherwise. */
	until: string;
	/** True when the group's other lines are hidden behind this one. */
	collapsed: boolean;
}

export type LogRow = DayRow | LineRow;

export interface RowOptions {
	/** Fold repeats; false shows every line (a text query is on). */
	collapse: boolean;
	/** Keys of the groups the user opened. */
	expanded: ReadonlySet<string>;
}

function sameGroup(a: LogEntry, b: LogEntry): boolean {
	return (
		a.msg === b.msg &&
		entryGroup(a) === entryGroup(b) &&
		(a.level ?? '').toLowerCase() === (b.level ?? '').toLowerCase()
	);
}

/** The index just past the run of entries from `start` that repeat entries[start] on the same day. */
function groupEnd(entries: LogEntry[], start: number, day: string): number {
	let end = start + 1;
	while (end < entries.length && sameGroup(entries[start], entries[end])) {
		const nextDay = dayLabel(entries[end]);
		if (nextDay !== '' && nextDay !== day) break;
		end += 1;
	}
	return end;
}

function lineRow(entries: LogEntry[], index: number, count: number, collapsed: boolean): LineRow {
	return {
		kind: 'line',
		entry: entries[index],
		key: String(index),
		count,
		until: count > 1 ? entryTimeLabel(entries[index + count - 1]) : '',
		collapsed
	};
}

/** One pass over the entries, in order: a day row where the date changes, then the group's first line and, unless folded, its repeats. */
export function buildRows(entries: LogEntry[], options: RowOptions): LogRow[] {
	const rows: LogRow[] = [];
	let day = '';
	let i = 0;
	while (i < entries.length) {
		const label = dayLabel(entries[i]);
		if (label !== '' && label !== day) {
			day = label;
			rows.push({ kind: 'day', label });
		}
		const end = groupEnd(entries, i, day);
		const count = end - i;
		const folded = options.collapse && count > 1 && !options.expanded.has(String(i));
		rows.push(lineRow(entries, i, count, folded));
		if (!folded) for (let j = i + 1; j < end; j += 1) rows.push(lineRow(entries, j, 1, false));
		i = end;
	}
	return rows;
}

/** The lines on screen: every line row, a folded group counting once. */
export function shownLines(rows: LogRow[]): number {
	return rows.filter((r) => r.kind === 'line').length;
}
