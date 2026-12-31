// Open arm the coverage tool reports that is Svelte's, not the component's:
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
// the title link's `{job.id}` compiles to `(...) ?? ''`, and a job id is a
// string.
// The active job row's expanded panel, rendered directly.
import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, within, cleanup } from '$lib/testing/render';
import ActiveJobRowDetails from '../ActiveJobRowDetails.svelte';
import { createJob } from '../../../../__fixtures__/job';
import { getVideoTypeConfig } from '$lib/jobs/type';
import type { JobView } from '$lib/types/api.gen';

type Defaults = NonNullable<Parameters<typeof renderComponent>[1]>;

function renderDetails(overrides: Partial<JobView> = {}, props: Record<string, unknown> = {}) {
	const job = createJob(overrides);
	return renderComponent(ActiveJobRowDetails, {
		props: {
			job,
			typeConfig: getVideoTypeConfig(null, job.disc_type ?? null),
			...props
		}
	} as Defaults);
}

/** The value cell that follows a label cell in the facts table. */
function valueCell(label: string): HTMLElement {
	const labelCell = screen.getByText(label, { selector: 'td' });
	return labelCell.nextElementSibling as HTMLElement;
}

describe('ActiveJobRowDetails', () => {
	afterEach(cleanup);

	it('links the title to the job page', () => {
		renderDetails({ id: 'job_9', title: 'Test Movie' });
		const link = screen.getByRole('link', { name: 'Test Movie' });
		expect(link).toHaveAttribute('href', '/jobs/job_9');
	});

	it('shows Untitled for an empty title', () => {
		renderDetails({ title: '' });
		expect(screen.getByRole('link', { name: 'Untitled' })).toBeInTheDocument();
	});

	it('shows the job id', () => {
		renderDetails({ id: 'job_42' });
		expect(valueCell('Job ID')).toHaveTextContent('job_42');
	});

	it('shows the type pill with its label and colour variables', () => {
		const typeConfig = getVideoTypeConfig(null, 'bluray');
		renderDetails({ disc_type: 'bluray' }, { typeConfig });
		const pill = within(valueCell('Type')).getByText(typeConfig.label);
		expect(pill.style.getPropertyValue('--jt-bg')).toBe(typeConfig.badgeBg);
		expect(pill.style.getPropertyValue('--jt-text')).toBe(typeConfig.badgeText);
	});

	it('shows the disc icon and label when the job has a disc type', () => {
		renderDetails({ disc_type: 'bluray' });
		const cell = valueCell('Disc');
		expect(cell).toHaveTextContent('Blu-ray');
		expect(cell.querySelector('svg')).toHaveAttribute('data-icon', 'disc');
	});

	it('shows a dash in the disc cell with no disc type', () => {
		renderDetails({ disc_type: undefined });
		const cell = valueCell('Disc');
		expect(cell).toHaveTextContent('-');
		expect(cell.querySelector('svg')).toBeNull();
	});

	it('shows the year', () => {
		renderDetails({ year: 2024 });
		expect(valueCell('Year')).toHaveTextContent('2024');
	});

	it('shows a dash for a missing year', () => {
		renderDetails({ year: null });
		expect(valueCell('Year')).toHaveTextContent('-');
	});

	const ripProgress = (done: number, total: number) => ({
		tracks_total: total,
		tracks_done: done,
		tracks_failed: 0,
		current_track_id: null,
		current_track_index: null
	});

	it('shows ripped over total tracks from rip_progress', () => {
		renderDetails({ rip_progress: ripProgress(3, 8) });
		expect(valueCell('Tracks')).toHaveTextContent('3 / 8 ripped');
	});

	it('shows a dash for tracks when the total is 0', () => {
		renderDetails({ rip_progress: ripProgress(0, 0) });
		expect(valueCell('Tracks').textContent?.trim()).toBe('-');
	});

	it('shows a dash for tracks without rip_progress', () => {
		renderDetails({ rip_progress: null });
		expect(valueCell('Tracks').textContent?.trim()).toBe('-');
	});

	it('gives a CD the square large poster class', () => {
		const { container } = renderDetails({ disc_type: 'cd', poster_url: 'http://x/p.jpg' });
		expect(container.querySelector('.job-active-row-poster-lg-square')).not.toBeNull();
	});

	it('leaves the large poster class off for other discs', () => {
		const { container } = renderDetails({ disc_type: 'bluray', poster_url: 'http://x/p.jpg' });
		expect(container.querySelector('.job-active-row-poster-lg')).not.toBeNull();
		expect(container.querySelector('.job-active-row-poster-lg-square')).toBeNull();
	});

	it('has no Progress row: the row header carries the progress', () => {
		renderDetails();
		expect(screen.queryByText('Progress', { selector: 'td' })).not.toBeInTheDocument();
	});
});

describe('the type pill edge', () => {
	it('carries the media tag edge: 1px of its own text at 40%', () => {
		const css = readFileSync(resolve(__dirname, '../ActiveJobRowDetails.svelte'), 'utf8').split('<style>')[1];
		const at = css.indexOf('.job-active-row-type-pill {');
		expect(at).toBeGreaterThan(-1);
		expect(css.slice(at).split('}')[0]).toMatch(
			/box-shadow: inset 0 0 0 1px color-mix\(in srgb, currentColor 40%, transparent\);/
		);
	});
});
