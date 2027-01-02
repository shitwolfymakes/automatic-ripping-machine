import { describe, it, expect, vi } from 'vitest';
import type { LogEntry } from '$lib/api/logs';
import { logService, serviceLabel } from '$lib/logs/service';
import {
	chipBackground,
	chipText,
	countLabel,
	dayLabel,
	entryTimeLabel,
	filterEntries,
	followLabel,
	formatCopyText,
	levelTag,
	levelTone,
	matchLabel,
	repeatsLabel,
	type LogFilter
} from '../view';

function entry(over: Partial<LogEntry> = {}): LogEntry {
	return {
		ts: null,
		level: 'info',
		service: 'arm-backend',
		logger: 'log',
		job_id: null,
		track_id: null,
		session_application_id: null,
		event: null,
		msg: 'evt',
		fields: {},
		exc: null,
		...over
	};
}

function filter(over: Partial<LogFilter> = {}): LogFilter {
	return { service: 'all', level: 'all', query: '', matchCase: false, ...over };
}

describe('filterEntries service filter', () => {
	const entries = [
		entry({ msg: 'b', service: 'arm-backend' }),
		entry({ msg: 'r', service: 'arm-ripper-SER1' }),
		entry({ msg: 't', service: 'arm-transcode-task_1' }),
		entry({ msg: 'o', service: 'mystery' })
	];
	const events = (f: Partial<LogFilter>) => filterEntries(entries, filter(f)).map((e) => e.msg);

	it('keeps only backend lines under backend', () => {
		expect(events({ service: 'backend' })).toEqual(['b']);
	});

	it('keeps only ripper lines under ripper', () => {
		expect(events({ service: 'ripper' })).toEqual(['r']);
	});

	it('keeps only transcode lines under transcode', () => {
		expect(events({ service: 'transcode' })).toEqual(['t']);
	});

	it('keeps a service outside the three groups only under all', () => {
		expect(events({ service: 'all' })).toEqual(['b', 'r', 't', 'o']);
		expect(events({ service: 'backend' })).not.toContain('o');
		expect(events({ service: 'ripper' })).not.toContain('o');
		expect(events({ service: 'transcode' })).not.toContain('o');
	});
});

describe('filterEntries level filter', () => {
	const entries = ['critical', 'error', 'warning', 'info', 'debug'].map((level) => entry({ level, msg: level }));
	const msgs = (level: LogFilter['level']) => filterEntries(entries, filter({ level })).map((e) => e.msg);

	it.each([
		['critical', ['critical']],
		['error', ['critical', 'error']],
		['warning', ['critical', 'error', 'warning']],
		['info', ['critical', 'error', 'warning', 'info']],
		['debug', ['critical', 'error', 'warning', 'info', 'debug']]
	] as const)('keeps %s and every higher level', (level, expected) => {
		expect(msgs(level)).toEqual(expected);
	});

	it('keeps every line under all', () => {
		expect(msgs('all')).toHaveLength(5);
	});

	it('matches the level case-insensitively', () => {
		const out = filterEntries([entry({ level: 'WARNING' })], filter({ level: 'warning' }));
		expect(out).toHaveLength(1);
	});

	it('ranks a null or unknown level as info', () => {
		const odd = [entry({ level: null as never }), entry({ level: 'trace' })];
		expect(filterEntries(odd, filter({ level: 'all' }))).toHaveLength(2);
		expect(filterEntries(odd, filter({ level: 'info' }))).toHaveLength(2);
		expect(filterEntries(odd, filter({ level: 'warning' }))).toHaveLength(0);
	});
});

describe('filterEntries text filter', () => {
	it('matches the query against the msg case-insensitively by default', () => {
		const out = filterEntries([entry({ msg: 'Disc Ejected' })], filter({ query: 'disc ejected' }));
		expect(out).toHaveLength(1);
	});

	it('matches the query against the event', () => {
		const out = filterEntries([entry({ event: 'rip.Started' })], filter({ query: 'RIP.started' }));
		expect(out).toHaveLength(1);
	});

	it('matches the query against the logger', () => {
		const out = filterEntries([entry({ logger: 'arm.Ripper' })], filter({ query: 'ARM.ripper' }));
		expect(out).toHaveLength(1);
	});

	it('matches across the msg, event and logger joined by spaces', () => {
		const out = filterEntries([entry({ msg: 'ms', event: 'ev', logger: 'lg' })], filter({ query: 'ev lg' }));
		expect(out).toHaveLength(1);
	});

	it('is exact under matchCase', () => {
		const entries = [entry({ msg: 'Disc' })];
		expect(filterEntries(entries, filter({ query: 'Disc', matchCase: true }))).toHaveLength(1);
		expect(filterEntries(entries, filter({ query: 'disc', matchCase: true }))).toHaveLength(0);
	});

	it('skips a null event and empty parts when joining', () => {
		const e = entry({ msg: 'a', event: null, logger: 'b' });
		expect(filterEntries([e], filter({ query: 'a b' }))).toHaveLength(1);
		expect(filterEntries([e], filter({ query: 'a  b' }))).toHaveLength(0);
		expect(filterEntries([entry({ msg: '', event: null, logger: '' })], filter({ query: 'x' }))).toHaveLength(0);
	});

	it('keeps every line for an empty query', () => {
		const entries = [entry({ msg: 'a' }), entry({ msg: 'b' })];
		expect(filterEntries(entries, filter({ query: '', matchCase: true }))).toHaveLength(2);
	});
});

describe('filterEntries combined filters', () => {
	it('requires the service, level and text filters together', () => {
		const entries = [
			entry({ msg: 'hit', level: 'error', service: 'arm-ripper-S' }),
			entry({ msg: 'hit', level: 'error', service: 'arm-backend' }),
			entry({ msg: 'hit', level: 'info', service: 'arm-ripper-S' }),
			entry({ msg: 'miss', level: 'error', service: 'arm-ripper-S' })
		];
		const out = filterEntries(entries, filter({ service: 'ripper', level: 'error', query: 'hit' }));
		expect(out).toEqual([entries[0]]);
	});

	it('keeps the order of the entries', () => {
		const entries = [entry({ msg: 'c' }), entry({ msg: 'a' }), entry({ msg: 'b' })];
		expect(filterEntries(entries, filter()).map((e) => e.msg)).toEqual(['c', 'a', 'b']);
	});
});

describe('countLabel', () => {
	it('shows just the total when nothing is hidden', () => {
		expect(countLabel(3, 3)).toBe('3 lines');
	});

	it('shows just the total for 0 of 0', () => {
		expect(countLabel(0, 0)).toBe('0 lines');
	});

	it('names the total and the shown count once a filter or a folded group hides some', () => {
		expect(countLabel(4, 28)).toBe('28 lines, 4 shown');
	});
});

describe('matchLabel', () => {
	it('uses the plural for 0', () => {
		expect(matchLabel(0)).toBe('0 matches');
	});

	it('uses the singular for 1', () => {
		expect(matchLabel(1)).toBe('1 match');
	});

	it('uses the plural for 2', () => {
		expect(matchLabel(2)).toBe('2 matches');
	});
});

describe('followLabel', () => {
	it('says Following whatever the waiting count', () => {
		expect(followLabel(true, 0)).toBe('Following');
		expect(followLabel(true, 3)).toBe('Following');
	});

	it('says Paused with nothing waiting', () => {
		expect(followLabel(false, 0)).toBe('Paused');
	});

	it('says Paused with 1 new line', () => {
		expect(followLabel(false, 1)).toBe('Paused | 1 new line');
	});

	it('says Paused with N new lines', () => {
		expect(followLabel(false, 2)).toBe('Paused | 2 new lines');
	});
});

describe('chipBackground', () => {
	it.each([
		['backend', 'var(--color-terminal-tag-backend)'],
		['ripper', 'var(--color-terminal-tag-ripper)'],
		['transcode', 'var(--color-terminal-tag-transcode)']
	] as const)('fills a %s chip from its terminal tag role', (service, fill) => {
		expect(chipBackground(service)).toBe(fill);
	});

	it('tints other from the terminal ink, which follows the mode', () => {
		expect(chipBackground('other')).toBe('color-mix(in srgb, var(--color-terminal-ink) 10%, transparent)');
	});
});

describe('chipText', () => {
	it.each([
		['backend', 'var(--color-on-terminal-tag-backend)'],
		['ripper', 'var(--color-on-terminal-tag-ripper)'],
		['transcode', 'var(--color-on-terminal-tag-transcode)']
	] as const)('colours a %s chip from the on- partner of its fill', (service, text) => {
		expect(chipText(service)).toBe(text);
	});

	it('reads other in the dim role', () => {
		expect(chipText('other')).toBe('var(--color-terminal-dim)');
	});
});

describe('levelTone', () => {
	it('maps warning to warning', () => {
		expect(levelTone('warning')).toBe('warning');
	});

	it('maps error and critical to danger', () => {
		expect(levelTone('error')).toBe('danger');
		expect(levelTone('critical')).toBe('danger');
	});

	it('maps debug to debug', () => {
		expect(levelTone('debug')).toBe('debug');
	});

	it('gives info no tone', () => {
		expect(levelTone('info')).toBeNull();
	});

	it('matches case-insensitively', () => {
		expect(levelTone('Error')).toBe('danger');
		expect(levelTone('DEBUG')).toBe('debug');
	});

	it('gives a null level no tone', () => {
		expect(levelTone(null as never)).toBeNull();
	});

	it('gives inherited object keys no tone', () => {
		expect(levelTone('constructor')).toBeNull();
		expect(levelTone('toString')).toBeNull();
		expect(levelTone('__proto__')).toBeNull();
	});
});

describe('entryTimeLabel', () => {
	it('formats a valid timestamp as local time without AM or PM', () => {
		const ts = '2026-01-02T03:04:05Z';
		expect(entryTimeLabel(entry({ ts }))).toBe(new Date(ts).toLocaleTimeString([], { hour12: false }));
	});

	it('is empty when the timestamp is missing', () => {
		expect(entryTimeLabel(entry({ ts: null }))).toBe('');
	});

	it('is empty when the timestamp does not parse', () => {
		expect(entryTimeLabel(entry({ ts: 'not a date' }))).toBe('');
	});
});

describe('formatCopyText', () => {
	it('writes one dated line per entry: local date, time, service and message, joined by newlines', () => {
		const ts = '2026-01-02T03:04:05Z';
		const d = new Date(ts);
		const date = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
		const time = d.toLocaleTimeString([], { hour12: false });
		const text = formatCopyText([
			entry({ msg: 'b', service: 'arm-backend', ts }),
			entry({ msg: 'r', service: 'arm-ripper-SER1', ts }),
			entry({ msg: 't', service: 'arm-transcode-task_1', ts }),
			entry({ msg: 'o', service: 'mystery', ts })
		]);
		const lines = text.split('\n');
		expect(lines).toHaveLength(4);
		expect(lines[0]).toBe(`${date} ${time} [${serviceLabel(logService('arm-backend'))}] b`);
		expect(lines[1]).toBe(`${date} ${time} [${serviceLabel(logService('arm-ripper-SER1'))}] r`);
		expect(lines[2]).toBe(`${date} ${time} [${serviceLabel(logService('arm-transcode-task_1'))}] t`);
		expect(lines[3]).toBe(`${date} ${time} [${serviceLabel(logService('mystery'))}] o`);
	});

	it('leaves the msg and the stamp blank when an entry has neither', () => {
		const text = formatCopyText([entry({ msg: '', ts: null })]);
		expect(text).toBe(` [${serviceLabel(logService('arm-backend'))}] `);
	});
});

describe('levelTag', () => {
	it.each([
		['debug', 'DEBUG'],
		['info', 'INFO'],
		['warning', 'WARN'],
		['error', 'ERROR'],
		['critical', 'CRIT'],
		['Warning', 'WARN']
	])('tags %s as %s', (level, tag) => {
		expect(levelTag(level)).toBe(tag);
	});

	it('leaves the column empty for a level it does not know, a null one and inherited keys', () => {
		expect(levelTag('notice')).toBe('');
		expect(levelTag(null as never)).toBe('');
		expect(levelTag('constructor')).toBe('');
	});
});

describe('entryTimeLabel and dayLabel formatters', () => {
	it('format through one shared formatter each, not a new one per call', () => {
		const spy = vi.spyOn(Intl, 'DateTimeFormat');
		const e = entry({ ts: '2026-12-29T13:09:55Z' });
		entryTimeLabel(e);
		dayLabel(e);
		entryTimeLabel(e);
		dayLabel(e);
		expect(spy).not.toHaveBeenCalled();
		spy.mockRestore();
	});
});

describe('dayLabel', () => {
	it("is the viewer's short weekday, day, month and year", () => {
		const ts = '2026-12-29T13:09:55Z';
		expect(dayLabel(entry({ ts }))).toBe(
			new Date(ts).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })
		);
	});

	it('is empty without a timestamp or with one that does not parse', () => {
		expect(dayLabel(entry({ ts: null }))).toBe('');
		expect(dayLabel(entry({ ts: 'soon' }))).toBe('');
	});
});

describe('repeatsLabel', () => {
	it('names the count and what the pill does next', () => {
		expect(repeatsLabel(9, true)).toBe('9 repeats, expand');
		expect(repeatsLabel(2, false)).toBe('2 repeats, collapse');
	});
});
