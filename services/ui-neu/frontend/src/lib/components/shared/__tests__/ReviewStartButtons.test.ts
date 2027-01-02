// The shared start buttons: Start rip, or the title-read outcomes when MakeMKV failed.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { renderComponent, screen, cleanup, fireEvent } from '$lib/testing/render';
import type { JobView } from '$lib/types/api.gen';
import type { ReviewGate } from '$lib/jobs/review-gate';
import { DiscReviewJobActions } from '$lib/stores/disc-review-job-actions.svelte';
import { actionsFor, createJob } from '../../../__fixtures__/job';
import ReviewStartButtons from '../ReviewStartButtons.svelte';

vi.mock('$lib/stores/auth', async () => {
	const { derived, writable } = await import('svelte/store');
	const _role = writable<string | null>('admin');
	return {
		role: { subscribe: _role.subscribe },
		isAdmin: derived(_role, (r) => r === 'admin'),
		// Test-only helper, not part of the real module's public API.
		__setRole: (r: string | null) => _role.set(r)
	};
});

async function setRole(role: string | null) {
	const auth = (await import('$lib/stores/auth')) as unknown as { __setRole: (r: string | null) => void };
	auth.__setRole(role);
}

function setup(options: { job?: JobView; gate?: Partial<ReviewGate>; previouslyRipped?: boolean } = {}) {
	const actions = new DiscReviewJobActions({ dismiss: vi.fn(), refresh: vi.fn() });
	const onstartrip = vi.fn();
	const onretrytitles = vi.fn();
	const onripwholedisc = vi.fn();
	renderComponent(ReviewStartButtons, {
		job: options.job ?? createJob({ status: 'awaiting_review', actions: actionsFor('awaiting_review') }),
		gate: {
			canStart: true,
			startBlocked: null,
			titlesFailed: false,
			retryPending: false,
			wholeDiscOffered: false,
			...options.gate
		},
		actions,
		previouslyRipped: options.previouslyRipped ?? false,
		onstartrip,
		onretrytitles,
		onripwholedisc
	});
	return { onstartrip, onretrytitles, onripwholedisc };
}

const maybeBtn = (name: string) => screen.queryByRole('button', { name });

beforeEach(async () => {
	await setRole('admin');
});
afterEach(() => {
	cleanup();
	vi.clearAllMocks();
});

describe('ReviewStartButtons', () => {
	it('shows Start rip at awaiting_review', async () => {
		const { onstartrip } = setup();
		await fireEvent.click(screen.getByRole('button', { name: 'Start rip' }));
		expect(onstartrip).toHaveBeenCalled();
	});

	it('shows Start on a ripped job awaiting identity', () => {
		setup({ job: createJob({ status: 'ripped', actions: actionsFor('ripped') }) });
		expect(maybeBtn('Start')).toBeInTheDocument();
		expect(maybeBtn('Start rip')).not.toBeInTheDocument();
	});

	it('shows Rip again when previouslyRipped', () => {
		setup({ previouslyRipped: true });
		expect(maybeBtn('Rip again')).toBeInTheDocument();
	});

	it('disables Start rip with the blocked reason as its title', () => {
		setup({ gate: { startBlocked: 'MakeMKV is still reading the titles' } });
		const button = screen.getByRole('button', { name: 'Start rip' });
		expect(button).toBeDisabled();
		expect(button).toHaveAttribute('title', 'MakeMKV is still reading the titles');
	});

	it('shows Retry title read, Rip as data disc and ISO dump when titles failed at the review gate', async () => {
		const { onretrytitles, onripwholedisc } = setup({ gate: { titlesFailed: true, wholeDiscOffered: true } });
		expect(maybeBtn('Start rip')).not.toBeInTheDocument();
		await fireEvent.click(screen.getByRole('button', { name: 'Retry title read' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Rip as data disc' }));
		await fireEvent.click(screen.getByRole('button', { name: 'ISO dump' }));
		expect(onretrytitles).toHaveBeenCalled();
		expect(onripwholedisc).toHaveBeenNthCalledWith(1, 'data');
		expect(onripwholedisc).toHaveBeenNthCalledWith(2, 'iso');
	});

	it('shows only Retry title read when titles failed at identified', () => {
		setup({ gate: { titlesFailed: true, wholeDiscOffered: false } });
		expect(maybeBtn('Retry title read')).toBeInTheDocument();
		expect(maybeBtn('Rip as data disc')).not.toBeInTheDocument();
		expect(maybeBtn('ISO dump')).not.toBeInTheDocument();
	});

	it('renders nothing for a non-admin', async () => {
		await setRole('viewer');
		setup();
		expect(screen.queryAllByRole('button')).toHaveLength(0);
	});

	it('renders nothing when canStart is false', () => {
		setup({ gate: { canStart: false } });
		expect(screen.queryAllByRole('button')).toHaveLength(0);
	});

	it('the md size is the full control height, as .btn', () => {
		const css = readFileSync(resolve(__dirname, '../ReviewStartButtons.svelte'), 'utf8').split('<style>')[1];
		const at = css.indexOf("[data-size='md'] {");
		expect(at).toBeGreaterThan(-1);
		const rule = css.slice(at).split('}')[0];
		expect(rule).toMatch(/min-height: var\(--control-h\);/);
		expect(rule).toMatch(/padding: 0.5rem 1rem;/);
	});
});

describe('ReviewStartButtons styles', () => {
	it('Start rip is the shared success button, with no success fill of its own', () => {
		setup();
		expect(screen.getByRole('button', { name: 'Start rip' })).toHaveClass('btn', 'btn-success');
		const css = readFileSync(resolve(__dirname, '../ReviewStartButtons.svelte'), 'utf8').split('<style>')[1];
		expect(css).not.toMatch(/var\(--color-success\)/);
		expect(css).not.toMatch(/var\(--color-on-success\)/);
	});
});
