<script lang="ts">
	import { untrack, type Snippet } from 'svelte';
	import { SvelteSet } from 'svelte/reactivity';
	import type { LogEntry } from '$lib/api/logs';
	import { entryGroup, serviceLabel } from '$lib/logs/service';
	import {
		chipBackground,
		chipText,
		countLabel,
		entryTimeLabel,
		filterEntries,
		followLabel,
		formatCopyText,
		levelTag,
		levelTone,
		repeatsLabel,
		type LogLevelFilter,
		type LogServiceFilter
	} from '$lib/logs/view';
	import { buildRows, shownLines } from '$lib/logs/rows';
	import { isTextField } from '$lib/utils/text-field';
	import { uiPrefs, setUiPref } from '$lib/stores/ui-prefs';
	import { ClipboardCopy } from '$lib/stores/clipboard-copy.svelte';
	import { FollowScroll } from '$lib/stores/follow-scroll.svelte';
	import LogSearchField from '$lib/components/logs/log-view/LogSearchField.svelte';
	import LogSegmentGroup from '$lib/components/logs/log-view/LogSegmentGroup.svelte';

	interface Props {
		entries: LogEntry[];
		error?: Error | null;
		/** First fetch pending: a loading line replaces the empty state. */
		loading?: boolean;
		search?: boolean;
		maxHeightClass?: string;
		/** Title-bar content (toggle, counts, links), rendered inside the frame. */
		header?: Snippet;
		/** When true only the title bar renders. */
		collapsed?: boolean;
		/** Running count of live lines received; drives the paused "N new
		 *  lines" count, which entries.length can't once a capped feed drops
		 *  old lines. Defaults to entries.length. */
		appended?: number;
		/** False while a parent hides the view; showing it again scrolls a following view to the latest line. */
		visible?: boolean;
	}

	let {
		entries,
		error = null,
		loading = false,
		search = false,
		maxHeightClass = 'max-h-96',
		header = undefined,
		collapsed = false,
		appended = undefined,
		visible = true
	}: Props = $props();

	let serviceFilter = $state<LogServiceFilter>('all');
	let levelFilter = $state<LogLevelFilter>('all');
	let searchText = $state('');
	let matchCase = $state(false);
	/** The first entries of the repeat groups the user opened; a text query opens them all instead. */
	const expanded = new SvelteSet<LogEntry>();
	const clip = new ClipboardCopy();
	let frameEl = $state<HTMLDivElement | null>(null);
	let viewEl = $state<HTMLDivElement | null>(null);
	const follow = new FollowScroll(() => viewEl);
	let searchField = $state<LogSearchField | null>(null);

	const wrap = $derived($uiPrefs.logWrap);

	const SERVICE_FILTERS: { key: LogServiceFilter; label: string }[] = [
		{ key: 'all', label: 'All' },
		{ key: 'backend', label: 'Backend' },
		{ key: 'ripper', label: 'Ripper' },
		{ key: 'transcode', label: 'Transcode' }
	];

	const LEVEL_FILTERS: { key: LogLevelFilter; label: string }[] = [
		{ key: 'all', label: 'All' },
		{ key: 'error', label: 'Error' },
		{ key: 'warning', label: 'Warning' },
		{ key: 'info', label: 'Info' },
		{ key: 'debug', label: 'Debug' }
	];

	const query = $derived(search ? searchText : '');
	const filtered = $derived(
		filterEntries(entries, {
			service: serviceFilter,
			level: levelFilter,
			query,
			matchCase
		})
	);

	const rows = $derived(buildRows(filtered, { collapse: query === '', expanded }));
	const shown = $derived(shownLines(rows));

	function toggleGroup(first: LogEntry): void {
		if (!expanded.delete(first)) expanded.add(first);
	}

	/** Copies every line that passes the filters, a folded group in full. */
	function copyLines(): void {
		clip.copy(formatCopyText(filtered));
	}

	// "/" focuses the search while focus is somewhere inside the frame and not
	// already in a text field. Listened on the window (rather than the frame
	// div) so the frame stays a plain, non-interactive container.
	function onWindowKeydown(e: KeyboardEvent): void {
		if (e.key !== '/' || !search || collapsed || searchField === null || frameEl === null) return;
		if (isTextField(e.target as HTMLElement | null)) return;
		if (!frameEl.contains(document.activeElement)) return;
		e.preventDefault();
		searchField.focus();
	}

	// Tracks the line count, the filter, the bound view and following, and
	// hands them to follow.sync. A hidden view counts as unbound, so showing it
	// again binds it anew. Opening a folded group is not tracked on purpose:
	// the reader who opened it stays where they are.
	$effect(() => {
		const total = appended ?? entries.length;
		void filtered.length;
		const view = visible ? viewEl : null;
		const following = follow.following;
		untrack(() => follow.sync(total, view, following));
	});
</script>

<svelte:window onkeydown={onWindowKeydown} />

<!-- One terminal window, painted from the terminal roles (a light panel in light mode, the
     primary-tinted dark well in dark mode): title bar, toolbar and lines all sit on the same
     panel; the follow state is a pill in the panel's corner. -->
<div class="log-view-frame" data-testid="log-view" data-collapsed={collapsed || undefined} bind:this={frameEl}>
	{#if header}
		<div class="log-view-titlebar" data-testid="log-view-titlebar">
			{@render header()}
		</div>
	{/if}

	{#if !collapsed}
		<div class="log-view-toolbar">
			<LogSegmentGroup
				label="Source"
				options={SERVICE_FILTERS}
				value={serviceFilter}
				testid="job-log-filter"
				onpick={(k) => (serviceFilter = k)}
			/>
			<span class="log-view-divider" aria-hidden="true"></span>
			<LogSegmentGroup
				label="Level"
				options={LEVEL_FILTERS}
				value={levelFilter}
				testid="job-log-level"
				onpick={(k) => (levelFilter = k)}
			/>
			{#if search}
				<LogSearchField bind:this={searchField} bind:text={searchText} bind:matchCase matches={filtered.length} />
			{/if}
			<div class="log-view-tools">
				<span class="log-view-count" data-testid="job-log-count">{countLabel(shown, entries.length)}</span>
				<button
					type="button"
					class="log-view-tool"
					aria-pressed={wrap}
					data-testid="job-log-wrap"
					onclick={() => setUiPref('logWrap', !wrap)}>Wrap</button
				>
				<button type="button" class="log-view-tool" data-testid="job-log-copy" onclick={copyLines}>
					<span aria-live="polite">{clip.copied ? 'Copied' : 'Copy'}</span>
				</button>
			</div>
		</div>

		<div class="relative">
			<div
				bind:this={viewEl}
				onscroll={follow.onScroll}
				data-testid="job-log-view"
				data-wrap={wrap}
				class="{maxHeightClass} log-view-terminal"
			>
				{#if loading}
					<p class="log-view-message">Loading log...</p>
				{:else if error}
					<p class="log-view-message" data-tone="error">{error.message}</p>
				{:else if entries.length === 0}
					<p class="log-view-message">No log lines for this job yet.</p>
				{:else}
					{#each rows as row (row.key)}
						{#if row.kind === 'day'}
							<div class="log-view-day" data-testid="job-log-day">
								<span>{row.label}</span>
							</div>
						{:else}
							{@const entry = row.entry}
							{@const svc = entryGroup(entry)}
							{@const tone = levelTone(entry.level)}
							<div class="flex items-start gap-2 py-0.5" data-testid="job-log-line" data-service={svc}>
								<span class="shrink-0 log-view-time">{entryTimeLabel(entry)}</span>
								<span class="shrink-0 log-view-level" data-testid="job-log-level" data-tone={tone}
									>{levelTag(entry.level)}</span
								>
								<span
									class="shrink-0 log-view-chip"
									style:--chip-bg={chipBackground(svc)}
									style:--chip-text={chipText(svc)}
								>
									{serviceLabel(svc)}
								</span>
								<span class="log-view-line" data-tone={tone}>{entry.msg}</span>
								{#if row.count > 1}
									<button
										type="button"
										class="shrink-0 log-view-repeats"
										data-testid="job-log-repeats"
										aria-expanded={!row.collapsed}
										aria-label={repeatsLabel(row.count, row.collapsed)}
										onclick={() => toggleGroup(entry)}>x{row.count}</button
									>
									{#if row.collapsed && row.until}
										<span class="shrink-0 log-view-until">until {row.until}</span>
									{/if}
								{/if}
							</div>
						{/if}
					{/each}
				{/if}
			</div>
			<!-- The corner of the well: whether the log follows new lines, and the way back to them. -->
			<div class="log-view-corner">
				<span class="log-view-pill" data-testid="job-log-follow"
					>{followLabel(follow.following, follow.newWhilePaused)}</span
				>
				<!-- Announced: only the switch between following and paused, not each new line's count. -->
				<span class="sr-only" aria-live="polite" data-testid="job-log-follow-live"
					>{follow.following ? 'Following' : 'Paused'}</span
				>
				{#if !follow.following}
					<button
						type="button"
						onclick={follow.jumpToLatest}
						data-testid="job-log-jump"
						class="btn btn-primary btn-sm log-view-jump"
					>
						Jump to latest
					</button>
				{/if}
			</div>
		</div>
	{/if}
</div>

<style>
	.log-view-frame {
		border-radius: var(--radius-lg);
		overflow: hidden;
		border: 1px solid color-mix(in srgb, var(--color-primary) 30%, transparent);
		background: var(--color-terminal-bg);
		color: var(--color-terminal-ink);
	}

	.log-view-titlebar {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: 0.75rem;
		padding: 0.625rem 0.875rem;
		background: color-mix(in srgb, var(--color-primary) 10%, transparent);
		border-bottom: 1px solid color-mix(in srgb, var(--color-primary) 22%, transparent);
	}
	.log-view-frame[data-collapsed='true'] .log-view-titlebar {
		border-bottom: 0;
	}
	/* :global: the title bar's links (btn-link) read the panel's link role */
	.log-view-titlebar :global(.btn-link) {
		font-size: 0.8125rem;
		color: var(--color-terminal-link);
	}

	.log-view-toolbar {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem 0.75rem;
		padding: 0.5rem 0.875rem;
		border-bottom: 1px solid color-mix(in srgb, var(--color-terminal-ink) 6%, transparent);
	}
	.log-view-divider {
		width: 1px;
		height: 18px;
		background: color-mix(in srgb, var(--color-terminal-ink) 12%, transparent);
	}

	.log-view-tools {
		display: flex;
		gap: 2px;
		margin-left: auto;
	}
	.log-view-tool {
		font-size: 0.75rem;
		line-height: 1rem;
		padding: 0.25rem 0.5625rem;
		border-radius: var(--radius-sm);
		color: var(--color-terminal-ink);
	}
	.log-view-tool:hover {
		background: color-mix(in srgb, var(--color-terminal-ink) 6%, transparent);
	}
	.log-view-tool[aria-pressed='true'] {
		background: var(--color-terminal-selected);
		color: var(--color-on-terminal-selected);
	}

	.log-view-terminal {
		overflow-y: auto;
		padding: 0.625rem 0.875rem;
		font-family: var(--font-mono);
		font-size: 0.75rem;
		line-height: 1.5;
	}
	.log-view-terminal[data-wrap='false'] {
		overflow-x: auto;
	}
	.log-view-message {
		font-size: 0.875rem;
		line-height: 1.25rem;
		color: var(--color-terminal-dim);
	}
	.log-view-message[data-tone='error'] {
		color: var(--color-terminal-danger);
	}
	.log-view-time {
		color: var(--color-terminal-dim);
	}
	/* the level tag: a fixed column between the time and the source chip, in the line's tone */
	.log-view-level {
		width: 2.375rem;
		font-size: 0.625rem;
		font-weight: 700;
		line-height: 1.25rem;
		letter-spacing: 0.02em;
	}
	.log-view-level[data-tone='debug'] {
		color: var(--color-terminal-dim);
	}
	.log-view-level[data-tone='warning'] {
		color: var(--color-terminal-warning);
	}
	.log-view-level[data-tone='danger'] {
		color: var(--color-terminal-danger);
	}
	/* a day divider: the date over a rule, where the calendar date changes */
	.log-view-day {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		margin: 0.375rem 0 0.125rem;
		font: 600 0.6875rem var(--font-mono);
		color: var(--color-terminal-dim);
	}
	.log-view-day::after {
		content: '';
		flex: 1;
		height: 1px;
		background: color-mix(in srgb, var(--color-terminal-ink) 12%, transparent);
	}
	/* a folded group's count pill and the time its last repeat arrived */
	.log-view-repeats {
		padding: 0 0.375rem;
		border-radius: 999px;
		font: 600 0.6875rem var(--font-mono);
		line-height: 1.125rem;
		margin-top: 1px;
		color: var(--color-terminal-ink);
		background: color-mix(in srgb, var(--color-terminal-ink) 10%, transparent);
	}
	.log-view-repeats:hover {
		background: color-mix(in srgb, var(--color-terminal-ink) 16%, transparent);
	}
	.log-view-until {
		font-size: 0.6875rem;
		line-height: 1.25rem;
		color: var(--color-terminal-dim);
	}
	.log-view-chip {
		border-radius: 3px;
		padding: 0 6px;
		font-size: 10px;
		line-height: 16px;
		font-weight: 600;
		background: var(--chip-bg);
		color: var(--chip-text);
	}
	.log-view-line {
		color: var(--color-terminal-ink);
	}
	.log-view-terminal[data-wrap='true'] .log-view-line {
		white-space: pre-wrap;
		word-break: break-all;
	}
	.log-view-terminal[data-wrap='false'] .log-view-line {
		white-space: pre;
	}
	.log-view-line[data-tone='debug'] {
		color: var(--color-terminal-dim);
	}
	.log-view-line[data-tone='warning'] {
		color: var(--color-terminal-warning);
	}
	.log-view-line[data-tone='danger'] {
		color: var(--color-terminal-danger);
	}

	.log-view-corner {
		position: absolute;
		bottom: 0.625rem;
		right: 0.875rem;
		display: flex;
		align-items: center;
		gap: 0.5rem;
		pointer-events: none;
	}
	.log-view-pill {
		border: 1px solid color-mix(in srgb, var(--color-primary) 45%, transparent);
		border-radius: 9999px;
		background: var(--color-terminal-bg);
		padding: 0.125rem 0.625rem;
		font: 600 0.6875rem var(--font-mono);
		color: var(--color-terminal-link);
	}
	.log-view-jump:not(:disabled) {
		border-radius: 9999px;
		box-shadow: var(--shadow-2);
		pointer-events: auto;
	}
	.log-view-count {
		align-self: center;
		margin-right: 0.375rem;
		font: 0.6875rem var(--font-mono);
		color: var(--color-terminal-dim);
	}
</style>
