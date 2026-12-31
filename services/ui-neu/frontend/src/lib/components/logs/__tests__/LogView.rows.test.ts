// The log viewer's rows: level tags, day dividers and folded repeats.
import { describe, it, expect, afterEach, vi } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent } from '$lib/testing/render';
import LogView from '$lib/components/logs/LogView.svelte';
import type { LogEntry } from '$lib/api/logs';
import { dayLabel, entryTimeLabel } from '$lib/logs/view';

function entry(over: Partial<LogEntry> = {}): LogEntry {
	return {
		ts: '2026-12-29T13:09:50Z',
		level: 'info',
		logger: 'arm',
		msg: 'reading',
		job_id: 'job_a',
		service: 'arm-ripper-1',
		track_id: null,
		session_application_id: null,
		event: null,
		fields: {},
		exc: null,
		...over
	};
}

const RUN: LogEntry[] = [
	entry({ ts: '2026-12-29T13:09:50Z' }),
	entry({ ts: '2026-12-29T13:09:52Z' }),
	entry({ ts: '2026-12-29T13:09:55Z' }),
	entry({ ts: '2026-12-30T15:00:00Z', msg: 'done', level: 'warning' })
];

const shown = () => screen.getAllByTestId('job-log-line').map((l) => l.querySelector('.log-view-line')!.textContent);

describe('LogView level tags', () => {
	afterEach(cleanup);

	it('tags every line with its level in a fixed column, in the line tone', () => {
		renderComponent(LogView, {
			props: {
				entries: [
					entry({ level: 'info', msg: 'i' }),
					entry({ level: 'warning', msg: 'w' }),
					entry({ level: 'error', msg: 'e' }),
					entry({ level: 'debug', msg: 'd' }),
					entry({ level: 'notice', msg: 'n' })
				]
			}
		});
		const tags = screen.getAllByTestId('job-log-level');
		expect(tags.map((t) => t.textContent)).toEqual(['INFO', 'WARN', 'ERROR', 'DEBUG', '']);
		expect(tags.map((t) => t.getAttribute('data-tone'))).toEqual([null, 'warning', 'danger', 'debug', null]);
		expect(tags[0]).toHaveClass('log-view-level');
	});
});

describe('LogView day dividers', () => {
	afterEach(cleanup);

	it('draws a dated row before the first line and wherever the day changes, as plain text, and keeps the time only on the lines', () => {
		renderComponent(LogView, { props: { entries: RUN } });
		const days = screen.getAllByTestId('job-log-day');
		expect(days.map((d) => d.textContent?.trim())).toEqual([dayLabel(RUN[0]), dayLabel(RUN[3])]);
		expect(days[0]).not.toHaveAttribute('role');
		expect(days[0]).not.toHaveAttribute('aria-label');
		expect(screen.getAllByTestId('job-log-line')[0].querySelector('.log-view-time')).toHaveTextContent(
			entryTimeLabel(RUN[0])
		);
	});
});

describe('LogView folded repeats', () => {
	afterEach(cleanup);

	it('folds adjacent repeats into the first line with a count pill and the last time, and counts the shown lines', () => {
		renderComponent(LogView, { props: { entries: RUN } });
		expect(shown()).toEqual(['reading', 'done']);
		const pill = screen.getByTestId('job-log-repeats');
		expect(pill).toHaveTextContent('x3');
		expect(pill).toHaveAttribute('aria-expanded', 'false');
		expect(pill).toHaveAccessibleName('3 repeats, expand');
		expect(screen.getByText(`until ${entryTimeLabel(RUN[2])}`)).toHaveClass('log-view-until');
		expect(screen.getByTestId('job-log-count')).toHaveTextContent('4 lines, 2 shown');
	});

	it('the pill expands the group and folds it again', async () => {
		renderComponent(LogView, { props: { entries: RUN } });
		const pill = screen.getByTestId('job-log-repeats');
		await fireEvent.click(pill);
		expect(shown()).toEqual(['reading', 'reading', 'reading', 'done']);
		expect(pill).toHaveAttribute('aria-expanded', 'true');
		expect(pill).toHaveAccessibleName('3 repeats, collapse');
		expect(screen.queryByText(/^until /)).toBeNull();
		expect(screen.getByTestId('job-log-count')).toHaveTextContent('4 lines');
		await fireEvent.click(pill);
		expect(shown()).toEqual(['reading', 'done']);
	});

	it('a text query opens every group and hides the pills; clearing it folds them again', async () => {
		renderComponent(LogView, { props: { entries: RUN, search: true } });
		const search = screen.getByTestId('job-log-search');
		await fireEvent.input(search, { target: { value: 'read' } });
		expect(shown()).toEqual(['reading', 'reading', 'reading']);
		expect(screen.queryByTestId('job-log-repeats')).toBeNull();
		expect(screen.getByTestId('job-log-count')).toHaveTextContent('4 lines, 3 shown');
		await fireEvent.input(search, { target: { value: '' } });
		expect(shown()).toEqual(['reading', 'done']);
	});

	it('an opened group stays open under a narrower filter, and a different group at its position stays folded', async () => {
		const entries = [
			...RUN.slice(0, 3),
			entry({ msg: 'z', service: 'arm-backend' }),
			entry({ msg: 'z', service: 'arm-backend' })
		];
		renderComponent(LogView, { props: { entries } });
		await fireEvent.click(screen.getAllByTestId('job-log-repeats')[0]);
		await fireEvent.click(screen.getByTestId('job-log-filter-backend'));
		expect(shown()).toEqual(['z']);
		expect(screen.getByTestId('job-log-repeats')).toHaveAttribute('aria-expanded', 'false');
		await fireEvent.click(screen.getByTestId('job-log-filter-ripper'));
		expect(shown()).toEqual(['reading', 'reading', 'reading']);
	});

	it('leaves out "until" when the last repeat has no time', () => {
		renderComponent(LogView, { props: { entries: [entry(), entry({ ts: null })] } });
		expect(screen.getByTestId('job-log-repeats')).toHaveTextContent('x2');
		expect(screen.queryByText(/^until/)).toBeNull();
	});

	it('Copy writes every line of a folded group, dated', async () => {
		const writeText = vi.fn().mockResolvedValue(undefined);
		Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
		renderComponent(LogView, { props: { entries: RUN } });
		await fireEvent.click(screen.getByTestId('job-log-copy'));
		const lines = (writeText.mock.calls[0][0] as string).split('\n');
		expect(lines).toHaveLength(4);
		expect(lines[0]).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \[Ripper\] reading$/);
	});
});
