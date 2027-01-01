import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { createRawSnippet } from 'svelte';
import { renderComponent, screen, fireEvent, waitFor, cleanup } from '$lib/testing/render';
import JobTitleBar from '../JobTitleBar.svelte';
import { createJob, createJobDetail } from '$lib/__fixtures__/job';
import { JobDetail } from '$lib/stores/job-detail.svelte';
import * as authStore from '$lib/stores/auth';
import type { JobView } from '$lib/types/api.gen';

vi.mock('$lib/stores/auth', async () => {
	const { derived, writable } = await import('svelte/store');
	const _role = writable<string | null>('admin');
	return {
		role: { subscribe: _role.subscribe },
		isAdmin: derived(_role, (r) => r === 'admin'),
		// Test-only helper - not part of the real module's public API.
		__setRole: (r: string | null) => _role.set(r)
	};
});

const setRole = (authStore as unknown as { __setRole: (r: string | null) => void }).__setRole;

const children = createRawSnippet(() => ({ render: () => '<span data-testid="actions">actions</span>' }));

function render(job: JobView) {
	const jobDetail = new JobDetail(() => 'job_1');
	jobDetail.detail = createJobDetail({ ...job, tracks: [] });
	const onsavetitle = vi.fn().mockResolvedValue(undefined);
	renderComponent(JobTitleBar, { job: jobDetail.detail.job, jobDetail, onsavetitle, children });
	return { onsavetitle };
}

const withMeta = (job: Partial<JobView>, imdb?: string) =>
	createJob({
		...job,
		metadata_json: {
			identity: { provider: 'omdb', external_ids: imdb ? { imdb } : {} }
		}
	});

beforeEach(() => setRole('admin'));
afterEach(cleanup);

describe('JobTitleBar', () => {
	it('shows the title and renders the children', () => {
		render(createJob({ title: 'Alien' }));
		expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Alien');
		expect(screen.getByTestId('actions')).toBeInTheDocument();
	});

	it('shows Untitled when the job has no title', () => {
		render(createJob({ title: null }));
		expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Untitled');
	});

	it('edits the title for an admin on a job that can be resolved, saving the raw value', async () => {
		const { onsavetitle } = render(createJob({ status: 'awaiting_user_id' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Edit Title' }));
		const input = screen.getByRole('textbox', { name: 'Title' });
		await fireEvent.input(input, { target: { value: 'New Name' } });
		await fireEvent.keyDown(input, { key: 'Enter' });
		await waitFor(() => expect(onsavetitle).toHaveBeenCalledWith('New Name'));
	});

	it('does not offer title editing for a guest', () => {
		setRole('guest');
		render(createJob({ status: 'awaiting_user_id' }));
		expect(screen.queryByRole('button', { name: 'Edit Title' })).not.toBeInTheDocument();
	});

	it('does not offer title editing when the job cannot be resolved', () => {
		render(createJob({ status: 'ripping' }));
		expect(screen.queryByRole('button', { name: 'Edit Title' })).not.toBeInTheDocument();
	});

	it('shows the status badge', () => {
		render(createJob({ status: 'ripping' }));
		expect(document.querySelector('.badge-hero')).toHaveTextContent('Ripping');
	});

	// The year, the type and the IMDb id are facts now (JobFactsGrid's Job and Sources columns).
	it('shows no year, media type or IMDb badge in the bar', () => {
		setRole('guest');
		render(withMeta({ disc_type: 'bluray', media_type: 'movie', year: 1979 }, 'tt0078748'));
		expect(screen.queryByText('(1979)')).not.toBeInTheDocument();
		expect(screen.queryByTestId('media-type-text')).not.toBeInTheDocument();
		expect(screen.queryByRole('link', { name: 'IMDb' })).not.toBeInTheDocument();
	});

	it('renders no multi-title or source badge, whatever provider_raw carries', () => {
		render(
			createJob({
				metadata_json: { provider_raw: { arm_server: { multi_title: true, source_type: 'iso' } } }
			})
		);
		expect(document.querySelector('.job-detail-multi-title-badge, .job-detail-source-badge')).toBeNull();
		expect(screen.queryByText('Multi-Title')).not.toBeInTheDocument();
		expect(screen.queryByText('ISO')).not.toBeInTheDocument();
	});

	it('shows the hero status badge before the title', () => {
		render(createJob({ title: 'Alien', status: 'awaiting_review' }));
		const badge = screen.getByText('Waiting for review').closest('.badge')!;
		expect(badge).toHaveClass('badge-hero');
		const h1 = screen.getByRole('heading', { level: 1 });
		expect(badge.compareDocumentPosition(h1) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
	});

	it('says not matched yet after the title when the job has no match', () => {
		render(createJob({ title: null, status: 'created' }));
		expect(screen.getByText('not matched yet')).toBeInTheDocument();
	});

	it('says nothing more after the title once the job has a match', () => {
		render(createJob({ title: 'Alien' }));
		expect(screen.queryByText('not matched yet')).toBeNull();
	});

	it('a guest sees the title as text', () => {
		setRole('guest');
		render(createJob({ title: 'Alien' }));
		expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Alien');
		expect(screen.queryByRole('textbox')).toBeNull();
		expect(screen.queryByRole('button')).toBeNull();
	});

	it('sits the badge in the title row', () => {
		render(createJob({ title: 'Alien', status: 'ripping' }));
		expect(document.querySelector('.badge-hero')!.closest('.job-title-row')).not.toBeNull();
	});

	it('gives the badge a line of its own: laid over the row it would cover the title and the buttons', () => {
		const css = readFileSync(resolve(__dirname, '../JobTitleBar.svelte'), 'utf8').split('<style>')[1];
		expect(css).toMatch(/\.job-title-badge\s*{[^}]*flex-basis: 100%;/);
		expect(css).not.toMatch(/position:\s*absolute/);
	});
});
