import { describe, it, expect } from 'vitest';
import type { LogEntry } from '$lib/api/logs';
import { buildRows, shownLines, type LogRow } from '../rows';
import { dayLabel, entryTimeLabel } from '../view';

function entry(over: Partial<LogEntry> = {}): LogEntry {
	return {
		ts: '2026-12-29T13:09:50Z',
		level: 'info',
		service: 'arm-ripper-1',
		logger: 'log',
		job_id: null,
		track_id: null,
		session_application_id: null,
		event: null,
		msg: 'reading',
		fields: {},
		exc: null,
		...over
	};
}

const NONE = new Set<LogEntry>();
const open = (entries: LogEntry[]) => buildRows(entries, { collapse: false, expanded: NONE });
const folded = (entries: LogEntry[], expanded = NONE) => buildRows(entries, { collapse: true, expanded });
const kinds = (rows: LogRow[]) => rows.map((r) => (r.kind === 'day' ? `day:${r.label}` : `${r.key}:${r.entry.msg}`));

describe('buildRows days', () => {
	it('opens with a day row and adds one wherever the date changes', () => {
		const a = entry({ ts: '2026-12-29T13:09:50Z', msg: 'a' });
		const b = entry({ ts: '2026-12-29T13:09:51Z', msg: 'b' });
		const c = entry({ ts: '2026-12-30T12:00:01Z', msg: 'c' });
		expect(kinds(open([a, b, c]))).toEqual([`day:${dayLabel(a)}`, '0:a', '1:b', `day:${dayLabel(c)}`, '2:c']);
	});

	it('lets a line without a timestamp join the current day, and starts with no day row when the first has none', () => {
		const a = entry({ ts: null, msg: 'a' });
		const b = entry({ ts: '2026-12-29T13:09:51Z', msg: 'b' });
		const c = entry({ ts: null, msg: 'c' });
		expect(kinds(open([a, b, c]))).toEqual(['0:a', `day:${dayLabel(b)}`, '1:b', '2:c']);
	});

	it('gives each day row a key of its own, even when a day comes round again out of order', () => {
		const a = entry({ ts: '2026-12-29T13:09:50Z', msg: 'a' });
		const b = entry({ ts: '2026-12-30T13:09:51Z', msg: 'b' });
		const c = entry({ ts: '2026-12-29T13:09:52Z', msg: 'c' });
		const days = open([a, b, c]).filter((r) => r.kind === 'day');
		expect(days.map((d) => d.label)).toEqual([dayLabel(a), dayLabel(b), dayLabel(c)]);
		expect(new Set(days.map((d) => d.key)).size).toBe(3);
	});

	it('is empty for no entries', () => {
		expect(open([])).toEqual([]);
	});
});

describe('buildRows repeats', () => {
	const run = [
		entry({ ts: '2026-12-29T13:09:50Z' }),
		entry({ ts: '2026-12-29T13:09:52Z' }),
		entry({ ts: '2026-12-29T13:09:55Z' }),
		entry({ ts: '2026-12-29T13:09:56Z', msg: 'done' })
	];

	it('folds adjacent lines with the same source, level and message into the first, with the count and the last time', () => {
		const rows = folded(run);
		expect(kinds(rows)).toEqual([`day:${dayLabel(run[0])}`, '0:reading', '3:done']);
		const first = rows[1] as Extract<LogRow, { kind: 'line' }>;
		expect(first.count).toBe(3);
		expect(first.until).toBe(entryTimeLabel(run[2]));
		expect(first.collapsed).toBe(true);
		const last = rows[2] as Extract<LogRow, { kind: 'line' }>;
		expect(last).toMatchObject({ count: 1, until: '', collapsed: false });
	});

	it('shows every line of a group the user expanded, the first still carrying the count', () => {
		const rows = folded(run, new Set([run[0]]));
		expect(kinds(rows)).toEqual([`day:${dayLabel(run[0])}`, '0:reading', '1:reading', '2:reading', '3:done']);
		expect(rows[1]).toMatchObject({ count: 3, collapsed: false, until: entryTimeLabel(run[2]) });
		expect(rows[2]).toMatchObject({ count: 1, collapsed: false });
	});

	it('shows every line as a line of its own when folding is off: no counts, no pills', () => {
		const rows = open(run);
		expect(kinds(rows)).toHaveLength(5);
		expect(rows.filter((r) => r.kind === 'line').every((r) => r.count === 1 && r.until === '' && !r.collapsed)).toBe(
			true
		);
	});

	it('finds an expanded group by its first entry, so the same lines under a narrower filter stay open and a different group at the same position stays folded', () => {
		const other = [entry({ msg: 'z', service: 'arm-backend' }), entry({ msg: 'z', service: 'arm-backend' })];
		const expanded = new Set([run[0]]);
		expect(folded(other, expanded)[1]).toMatchObject({ count: 2, collapsed: true });
		expect(folded(run.slice(0, 3), expanded)[1]).toMatchObject({ count: 3, collapsed: false });
	});

	it('starts a new group after a different line, a different level or another source', () => {
		const rows = folded([
			entry({ msg: 'x' }),
			entry({ msg: 'x', level: 'warning' }),
			entry({ msg: 'x', level: 'warning', service: 'arm-backend' }),
			entry({ msg: 'x', level: 'warning', service: 'arm-backend' })
		]);
		expect(kinds(rows).slice(1)).toEqual(['0:x', '1:x', '2:x']);
		expect(rows[3]).toMatchObject({ count: 2, collapsed: true });
	});

	it('treats a missing level as the empty level, so two unlevelled repeats fold', () => {
		const rows = folded([entry({ level: null as never }), entry({ level: null as never })]);
		expect(rows).toHaveLength(2);
		expect(rows[1]).toMatchObject({ count: 2 });
	});

	it('matches the level case-insensitively', () => {
		const rows = folded([entry({ level: 'INFO' }), entry({ level: 'info' })]);
		expect(rows).toHaveLength(2);
		expect(rows[1]).toMatchObject({ count: 2 });
	});

	it('does not fold across a day divider', () => {
		const rows = folded([entry({ ts: '2026-12-29T13:59:59Z' }), entry({ ts: '2026-12-30T12:00:01Z' })]);
		expect(rows.filter((r) => r.kind === 'line')).toHaveLength(2);
		expect(rows.filter((r) => r.kind === 'day')).toHaveLength(2);
	});

	it('folds a line without a timestamp into the running group', () => {
		const rows = folded([entry(), entry({ ts: null })]);
		expect(rows).toHaveLength(2);
		expect(rows[1]).toMatchObject({ count: 2, until: '' });
	});
});

describe('shownLines', () => {
	it('counts the line rows, not the day rows', () => {
		const rows = folded([
			entry({ ts: '2026-12-29T13:09:50Z' }),
			entry({ ts: '2026-12-29T13:09:52Z' }),
			entry({ ts: '2026-12-30T13:09:52Z', msg: 'z' })
		]);
		expect(rows).toHaveLength(4);
		expect(shownLines(rows)).toBe(2);
	});
});
