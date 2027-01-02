<script lang="ts">
	import Alert from '$lib/components/shared/Alert.svelte';
	import { onMount, untrack } from 'svelte';
	import { errorMessage } from '$lib/utils/errors';
	import type {
		ExtrasPresetsResponse,
		MediaType,
		MusicCoverMaxSize,
		MusicCoverSize,
		MusicGenreLimit,
		MusicTagField,
		SessionView,
		RipPresetView,
		TranscodePresetView
	} from '$lib/types/api.gen';
	import { transcodePresetFits } from '$lib/sessions/sessions';
	import type { JoinedSession } from '../../stores/sessions-data.svelte';
	import { createSession, updateSession } from '$lib/api/sessions';
	import type { EditorStatus } from '$lib/ui/editor-status';
	import { fetchExtrasPresets } from '$lib/api/naming';
	import OutputPathField from './OutputPathField.svelte';
	import ExtrasEditor from './ExtrasEditor.svelte';
	import {
		allOnPreset,
		hasExtras,
		presetSet,
		switchVariant,
		type ExtrasTemplates
	} from '../../sessions/extras-presets';
	import { errorId, focusFirstInvalid, invalidAttrs } from '$lib/ui/form-validation';
	import FieldLabel from '$lib/components/shared/FieldLabel.svelte';
	import CheckListField from '$lib/components/shared/CheckListField.svelte';
	import {
		ALL_MUSIC_TAGS,
		COVER_MAX_SIZE_OPTIONS,
		COVER_SIZE_OPTIONS,
		DEFAULT_COVER_MAX_SIZE,
		DEFAULT_COVER_SIZE,
		DEFAULT_GENRE_LIMIT,
		DEFAULT_GENRE_MIN_USAGE,
		GENRE_LIMIT_OPTIONS,
		genreMinUsageOptions,
		MUSIC_TAG_OPTIONS
	} from '$lib/sessions/music-tags';
	import {
		FIELD_IDS,
		REMOVE_RAW_HELP_ID,
		REMOVE_RAW_ID,
		SESSION_FIELDS,
		SESSION_FIELD_ORDER,
		parseOverrides,
		sessionErrors,
		sessionUpdate,
		sessionCreate,
		showsCoverSize,
		showsGenreLimit,
		showsMusicTags,
		type SessionForm
	} from '../../sessions/session-form';

	interface Props {
		session?: JoinedSession | null;
		ripPresets: RipPresetView[];
		transcodePresets: TranscodePresetView[];
		oncreaterip: () => void;
		oncreatetranscode: () => void;
		onsaved: (s: SessionView) => void;
		preselectRipId?: string;
		preselectTranscodeId?: string;
		/** The hosting EditorSidebar's footer owns the buttons and submits this form by id. */
		formId: string;
		/** Reports the save state to the hosting footer, whenever it changes. */
		onstatus?: (status: EditorStatus) => void;
	}

	let {
		session,
		ripPresets,
		transcodePresets,
		oncreaterip,
		oncreatetranscode,
		onsaved,
		preselectRipId,
		preselectTranscodeId,
		formId,
		onstatus
	}: Props = $props();

	const MEDIA_TYPES: { value: MediaType; label: string }[] = [
		{ value: 'movie', label: 'Movie' },
		{ value: 'tv', label: 'TV' },
		{ value: 'music', label: 'Music' },
		{ value: 'data', label: 'Data' },
		{ value: 'iso', label: 'ISO' }
	];

	// Form state
	let name = $state(session?.name ?? '');
	let mediaType = $state<MediaType>(session?.media_type ?? 'movie');
	let ripId = $state(session?.rip_preset_id ?? '');
	let tcId = $state(session?.transcode_preset_id ?? '');
	let template = $state(session?.output_path_template ?? '');
	let removeRaw = $state(session?.remove_raw_on_complete ?? true);
	// A movie or TV session's extras templates; null for any other media type, and for a new session until the
	// presets they start from have loaded.
	let extras = $state<ExtrasTemplates | null>(session?.extras_templates ?? null);
	// A new session ticks one version of a film a disc holds more than once.
	let oneVersion = $state(session?.tick_one_version ?? true);
	let extrasPresets = $state<ExtrasPresetsResponse | null>(null);
	let extrasPresetsError = $state<string | null>(null);
	let overridesJson = $state(session?.overrides_json ? JSON.stringify(session.overrides_json, null, 2) : '');
	let musicTags = $state<MusicTagField[]>([...(session?.music_tag_fields ?? ALL_MUSIC_TAGS)]);
	let coverSize = $state<MusicCoverSize>(session?.music_cover_size ?? DEFAULT_COVER_SIZE);
	let coverMaxSize = $state<MusicCoverMaxSize>(session?.music_cover_max_size ?? DEFAULT_COVER_MAX_SIZE);
	let genreLimit = $state<MusicGenreLimit>(session?.music_genre_limit ?? DEFAULT_GENRE_LIMIT);
	let genreMinUsage = $state<number>(session?.music_genre_min_usage ?? DEFAULT_GENRE_MIN_USAGE);
	// The Advanced section opens itself when Save sends focus to the overrides field inside it.
	let advancedOpen = $state(false);
	let submitError = $state<string | null>(null);
	let submitting = $state(false);

	// Derived options filtered by media type
	let ripOptions = $derived(ripPresets.filter((p) => p.media_type === mediaType));
	// A movie or TV transcode preset fits a session of either.
	let tcOptions = $derived(transcodePresets.filter((p) => transcodePresetFits(p.media_type, mediaType)));

	// Apply preselect when parent sets them (after inline-create)
	$effect(() => {
		if (preselectRipId) {
			ripId = preselectRipId;
		}
	});
	$effect(() => {
		if (preselectTranscodeId) {
			tcId = preselectTranscodeId;
		}
	});

	onMount(async () => {
		try {
			extrasPresets = await fetchExtrasPresets();
		} catch (err) {
			extrasPresetsError = errorMessage(err, 'Failed to load the extras presets');
		}
	});

	// A new movie or TV session starts on the Folders preset.
	$effect(() => {
		if (hasExtras(mediaType) && extras === null && extrasPresets) {
			extras = allOnPreset(presetSet(extrasPresets, mediaType, !!tcId), 'folders');
		}
	});

	// Gaining or losing a transcode preset moves the templates still on a preset to the matching variant. The
	// variant the map is in is state, so a preset changed before the presets arrived is applied once they have.
	let extrasVariant = $state(!!tcId);
	$effect(() => {
		const has = !!tcId;
		const presets = extrasPresets;
		const before = untrack(() => extrasVariant);
		if (!presets || has === before) return;
		extrasVariant = has;
		untrack(() => {
			if (extras && hasExtras(mediaType)) extras = switchVariant(extras, presets, mediaType, before, has);
		});
	});

	const isEdit = $derived(!!session);
	// Built-in sessions are read-only — every field is locked, no save path.
	const readOnly = $derived(session?.is_builtin ?? false);
	// Marks show from the first Save on, and each clears once its field is valid.
	let attempted = $state(false);
	const inputs = $derived({ name, ripId, template, overridesText: overridesJson });
	const errors = $derived(attempted ? sessionErrors(inputs) : {});

	$effect(() => {
		onstatus?.({ submitting, note: tcId ? '' : 'Rips only, no transcode step.' });
	});

	// The media chips are disabled on edit and for a built-in session, so this
	// only runs while the media type may still change.
	function switchMediaType(mt: MediaType) {
		mediaType = mt;
		extras = null;
		ripId = '';
		tcId = '';
	}

	function handleRipChange(e: Event) {
		const val = (e.target as HTMLSelectElement).value;
		if (val === '__create_rip__') {
			// revert the select and delegate to parent
			(e.target as HTMLSelectElement).value = ripId;
			oncreaterip();
		} else {
			ripId = val;
		}
	}

	function handleTcChange(e: Event) {
		const val = (e.target as HTMLSelectElement).value;
		if (val === '__create_tc__') {
			(e.target as HTMLSelectElement).value = tcId;
			oncreatetranscode();
		} else {
			tcId = val;
		}
	}

	async function handleSubmit(e: SubmitEvent) {
		e.preventDefault();
		if (readOnly) return; // built-ins can't be saved
		attempted = true;
		const found = sessionErrors(inputs);
		if (SESSION_FIELDS.overrides in found) advancedOpen = true;
		if (await focusFirstInvalid(found, SESSION_FIELD_ORDER)) return;
		submitError = null;

		const form: SessionForm = {
			name,
			mediaType,
			ripId,
			tcId,
			template,
			// Without the presets the map could not be switched here: leave it out, and the backend moves a stored
			// map's presets with the transcode preset itself.
			extras: extrasPresets ? extras : null,
			oneVersion,
			overrides: parseOverrides(overridesJson),
			musicTags,
			coverSize,
			coverMaxSize,
			genreLimit,
			genreMinUsage,
			removeRaw
		};

		submitting = true;
		try {
			const result = session
				? await updateSession(session.id, sessionUpdate(form))
				: await createSession(sessionCreate(form));
			onsaved(result);
		} catch (err) {
			submitError = errorMessage(err, 'Failed to save session');
		} finally {
			submitting = false;
		}
	}
</script>

<div class="stack stack-lg">
	<form id={formId} onsubmit={handleSubmit} class="stack stack-lg">
		{#if readOnly}
			<Alert tone="warning" data-testid="sb-builtin-note" role="status">
				This is a built-in session and can't be edited. Clone it to make an editable copy.
			</Alert>
		{/if}

		<!-- Session name -->
		<div class="field">
			<FieldLabel for={SESSION_FIELDS.name} label="Session name" docsId={FIELD_IDS.name} />
			<input
				id={SESSION_FIELDS.name}
				type="text"
				bind:value={name}
				placeholder="e.g. Movies: Archive"
				disabled={readOnly}
				{...invalidAttrs(SESSION_FIELDS.name, errors[SESSION_FIELDS.name])}
			/>
			{@render fieldError(SESSION_FIELDS.name)}
		</div>

		<!-- Media type segmented control -->
		<div class="field">
			<FieldLabel label="Media type" docsId={FIELD_IDS.media_type} />
			<div class="cluster">
				{#each MEDIA_TYPES as mt (mt.value)}
					<button
						type="button"
						onclick={() => switchMediaType(mt.value)}
						disabled={isEdit || readOnly}
						aria-pressed={mediaType === mt.value}
						class="chip session-builder-media-chip"
					>
						{mt.label}
					</button>
				{/each}
			</div>
		</div>

		<!-- Rip preset -->
		<div class="field">
			<FieldLabel for={SESSION_FIELDS.rip} label="Rip preset" docsId={FIELD_IDS.rip_preset} required />
			<select
				id={SESSION_FIELDS.rip}
				value={ripId}
				onchange={handleRipChange}
				disabled={readOnly}
				{...invalidAttrs(SESSION_FIELDS.rip, errors[SESSION_FIELDS.rip])}
			>
				<option value="">Select a rip preset</option>
				{#each ripOptions as rp (rp.id)}
					<option value={rp.id}>{rp.name}</option>
				{/each}
				<option value="__create_rip__">+ Create new rip preset...</option>
			</select>
			{@render fieldError(SESSION_FIELDS.rip)}
		</div>

		<!-- Transcode preset (optional) -->
		<div class="field">
			<FieldLabel for="sb-tc" label="Transcode preset" docsId={FIELD_IDS.transcode_preset}>
				{#snippet marks()}<span class="session-builder-optional">(optional)</span>{/snippet}
			</FieldLabel>
			<select id="sb-tc" value={tcId} onchange={handleTcChange} disabled={readOnly}>
				<option value="">No transcode, rip only</option>
				{#each tcOptions as tc (tc.id)}
					<option value={tc.id}>{tc.name}</option>
				{/each}
				<option value="__create_tc__">+ Create new transcode preset...</option>
			</select>
		</div>

		<!-- Output path template -->
		<div class="field">
			<FieldLabel for={SESSION_FIELDS.path} label="Output path" docsId={FIELD_IDS.output_path} required />
			<OutputPathField
				id={SESSION_FIELDS.path}
				errorId={errors[SESSION_FIELDS.path] ? errorId(SESSION_FIELDS.path) : undefined}
				value={template}
				{mediaType}
				onchange={(v) => {
					template = v;
				}}
				has_transcode_preset={!!tcId}
				disabled={readOnly}
			/>
			{@render fieldError(SESSION_FIELDS.path)}
		</div>

		<!-- Versions: a video disc can hold the same film more than once -->
		{#if hasExtras(mediaType)}
			<div class="field">
				<FieldLabel for="sb-versions" label="Versions" docsId={FIELD_IDS.versions} />
				<select
					id="sb-versions"
					value={oneVersion ? 'one' : 'all'}
					onchange={(e) => (oneVersion = e.currentTarget.value === 'one')}
					disabled={readOnly}
				>
					<option value="one">One per film</option>
					<option value="all">Every version</option>
				</select>
			</div>
		{/if}

		<!-- Extras templates: movie and TV sessions -->
		{#if hasExtras(mediaType)}
			<div class="field">
				<FieldLabel label="Extras" docsId={FIELD_IDS.extras} />
				{#if extras && extrasPresets}
					<ExtrasEditor
						{mediaType}
						templates={extras}
						presets={presetSet(extrasPresets, mediaType, !!tcId)}
						hasTranscodePreset={!!tcId}
						onchange={(v) => {
							extras = v;
						}}
						disabled={readOnly}
					/>
				{:else if extrasPresetsError}
					<p class="field-error">{extrasPresetsError}</p>
				{/if}
			</div>
		{/if}

		<!-- Music file tags: a music session that encodes -->
		{#if showsMusicTags(mediaType, tcId)}
			<div class="field" data-testid="sb-music-tags">
				<FieldLabel label="Music file tags" docsId={FIELD_IDS.music_tags} />
				<CheckListField
					options={MUSIC_TAG_OPTIONS}
					bind:value={musicTags}
					legend="Music file tags"
					idPrefix="sb-music-tag"
					helpId="sb-music-tags-help"
					disabled={readOnly}
				/>
				<p class="field-help" id="sb-music-tags-help">
					What this session writes into each track it encodes. An unticked tag is left out of the file.
				</p>
			</div>
		{/if}

		<!-- Minimal genre usage: when the genre is one of the music tags -->
		{#if showsGenreLimit(mediaType, tcId, musicTags)}
			<div class="field" data-testid="sb-genre-min-usage">
				<FieldLabel for="sb-genre-min-usage" label="Minimal genre usage" docsId={FIELD_IDS.genre_min_usage} />
				<select
					id="sb-genre-min-usage"
					bind:value={genreMinUsage}
					aria-describedby="sb-genre-min-usage-help"
					disabled={readOnly}
				>
					{#each genreMinUsageOptions(genreMinUsage) as option (option.value)}
						<option value={option.value}>{option.label}</option>
					{/each}
				</select>
				<p class="field-help" id="sb-genre-min-usage-help">
					How popular a genre must be to be written, as a share of the track's most voted genre. At 90%, as in Picard,
					usually only the top genre is written. Lower it to write more.
				</p>
			</div>
		{/if}

		<!-- Max genres: when the genre is one of the music tags -->
		{#if showsGenreLimit(mediaType, tcId, musicTags)}
			<div class="field" data-testid="sb-genre-limit">
				<FieldLabel for="sb-genre-limit" label="Max genres" docsId={FIELD_IDS.genre_limit} />
				<select id="sb-genre-limit" bind:value={genreLimit} aria-describedby="sb-genre-limit-help" disabled={readOnly}>
					{#each GENRE_LIMIT_OPTIONS as option (option.value)}
						<option value={option.value}>{option.label}</option>
					{/each}
				</select>
				<p class="field-help" id="sb-genre-limit-help">
					How many of the genres popular enough to write the genre tag holds, most votes first. Unlimited writes all of
					them.
				</p>
			</div>
		{/if}

		<!-- Cover art size: when the cover is one of the music tags -->
		{#if showsCoverSize(mediaType, tcId, musicTags)}
			<div class="field" data-testid="sb-cover-size">
				<FieldLabel for="sb-cover-size" label="Cover art size" docsId={FIELD_IDS.cover_size} />
				<select id="sb-cover-size" bind:value={coverSize} aria-describedby="sb-cover-size-help" disabled={readOnly}>
					{#each COVER_SIZE_OPTIONS as option (option.value)}
						<option value={option.value}>{option.label}</option>
					{/each}
				</select>
				<p class="field-help" id="sb-cover-size-help">
					The Cover Art Archive image embedded in each track, by its longest side. A cover uploaded smaller than the
					size chosen is embedded as uploaded. A cover URL entered on the job is used as entered.
				</p>
			</div>
		{/if}

		<!-- Max cover file size: with the cover size -->
		{#if showsCoverSize(mediaType, tcId, musicTags)}
			<div class="field" data-testid="sb-cover-max-size">
				<FieldLabel for="sb-cover-max-size" label="Max cover file size" docsId={FIELD_IDS.cover_max_size} />
				<select
					id="sb-cover-max-size"
					bind:value={coverMaxSize}
					aria-describedby="sb-cover-max-size-help"
					disabled={readOnly}
				>
					{#each COVER_MAX_SIZE_OPTIONS as option (option.value)}
						<option value={option.value}>{option.label}</option>
					{/each}
				</select>
				<p class="field-help" id="sb-cover-max-size-help">
					The largest cover file each track embeds. A Cover Art Archive cover over it is embedded at the next smaller
					size that fits. A cover URL entered on the job over it is skipped.
				</p>
			</div>
		{/if}

		<!-- Raw cleanup once the session finishes a job -->
		<div class="stack">
			<div class="field field-row">
				<input
					id={REMOVE_RAW_ID}
					type="checkbox"
					bind:checked={removeRaw}
					disabled={readOnly}
					aria-describedby={REMOVE_RAW_HELP_ID}
				/>
				<FieldLabel for={REMOVE_RAW_ID} label="Remove raw files when complete" docsId={FIELD_IDS.remove_raw} />
			</div>
			<p class="field-help" id={REMOVE_RAW_HELP_ID}>
				When this session finishes a job, delete the job's raw rip. Kept if anything failed or another session is still
				running. Turn off to apply another session to the same rip later.
			</p>
		</div>

		<!-- Advanced (collapsed) -->
		<details class="session-builder-advanced" bind:open={advancedOpen}>
			<summary class="session-builder-advanced-summary"> Advanced </summary>
			<div class="stack stack-sm session-builder-advanced-body">
				<FieldLabel for={SESSION_FIELDS.overrides} label="Overrides JSON" docsId={FIELD_IDS.overrides} />
				<textarea
					id={SESSION_FIELDS.overrides}
					class="mono field-control"
					rows="4"
					bind:value={overridesJson}
					placeholder={`{"key": "value"}`}
					disabled={readOnly}
					{...invalidAttrs(SESSION_FIELDS.overrides, errors[SESSION_FIELDS.overrides])}></textarea>
				{@render fieldError(SESSION_FIELDS.overrides)}
			</div>
		</details>

		{#if submitError}
			<p class="field-error">{submitError}</p>
		{/if}
	</form>
</div>

{#snippet fieldError(id: string)}
	{#if errors[id]}<p class="field-error" id={errorId(id)}>{errors[id]}</p>{/if}
{/snippet}

<style>
	/* text-red-500 (same shade in both modes). --color-danger is red-600 in light / red-400 in
	   dark, a mode-dependent shift; accepted since no mode-independent danger role exists. */
	/* text-xs text-gray-400 (gray-500 in dark) - text-faint
	   already flips gray-400/gray-500 across modes, matching exactly. */
	.session-builder-optional {
		font-size: 0.75rem;
		line-height: 1rem;
		color: var(--color-text-faint);
	}
	/* media-type chips are rounded-md border px-3 py-1 text-sm
	   font-medium - chip's own radius (--radius-sm), padding (0.125rem
	   0.375rem) and size (0.75rem) are tuned for the tighter filter-pill look,
	   so the segmented-control metrics are restated here on top of chip's
	   base cursor/transition/selected-state colours. */
	.session-builder-media-chip {
		border: 1px solid var(--color-border-strong);
		border-radius: var(--radius-md);
		background: var(--color-surface-raised);
		padding: 0.25rem 0.75rem;
		font-size: 0.875rem;
		line-height: 1.25rem;
		font-weight: 500;
		color: var(--color-text-secondary);
	}
	.session-builder-media-chip:hover {
		background: var(--color-primary-tint-1);
	}
	.session-builder-media-chip[aria-pressed='true'] {
		border-color: var(--color-primary);
		background: var(--color-primary);
		color: var(--color-on-primary);
	}
	.session-builder-media-chip:disabled {
		border-color: transparent;
		background: var(--color-disabled-fill);
		color: var(--color-text-muted);
		cursor: not-allowed;
	}
	/* a plain neutral-bordered disclosure with no equivalent block. */
	.session-builder-advanced {
		border: 1px solid var(--color-border);
		border-radius: var(--radius-md);
	}
	.session-builder-advanced-summary {
		cursor: pointer;
		user-select: none;
		padding: 0.5rem 0.75rem;
		font-size: 0.875rem;
		line-height: 1.25rem;
		font-weight: 500;
		color: var(--color-text-secondary);
	}
	.session-builder-advanced-body {
		padding: 0.5rem 0.75rem 0.75rem;
	}
	/* text-xs font-medium
	   (12px/16px) - field-label's own default is 0.875rem/1.25rem/600, tuned
	   for a top-level field label, not this smaller nested-textarea caption. */
	/* :global: the label is rendered by the child FieldLabel component, outside this component's own template */
	.session-builder-advanced-body :global(.field-label) {
		font-size: 0.75rem;
		line-height: 1rem;
		font-weight: 500;
		color: var(--color-text-secondary);
	}
</style>
