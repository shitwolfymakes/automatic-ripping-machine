<script lang="ts">
	import type { ExtrasPresetSet } from '$lib/types/api.gen';
	import { extraRoleLabel } from '../../jobs/track-roles';
	import {
		allOnPreset,
		extrasRoles,
		matchingPreset,
		type ExtrasMediaType,
		type ExtrasPresetName,
		type ExtrasTemplates
	} from '../../sessions/extras-presets';
	import FieldLabel from '$lib/components/shared/FieldLabel.svelte';
	import { FIELD_IDS } from '../../sessions/session-form';
	import OutputPathField from './OutputPathField.svelte';

	interface Props {
		/** One template per extra role. */
		templates: ExtrasTemplates;
		/** The session's media type: a film's extras sit beside the film, a show's in the show folder. */
		mediaType: ExtrasMediaType;
		/** The presets that fit the session's transcode step. */
		presets: ExtrasPresetSet;
		hasTranscodePreset: boolean;
		onchange: (templates: ExtrasTemplates) => void;
		disabled?: boolean;
	}

	let { templates, mediaType, presets, hasTranscodePreset, onchange, disabled = false }: Props = $props();

	const CHOICES: { value: ExtrasPresetName | 'custom'; label: string }[] = [
		{ value: 'folders', label: 'Folders' },
		{ value: 'suffix', label: 'Suffix' },
		{ value: 'custom', label: 'Custom' }
	];

	// Roles the operator chose Custom for; a template that matches no preset is Custom without a choice.
	let customRoles = $state<string[]>([]);

	const roles = $derived(extrasRoles(presets));

	function choiceOf(role: string): ExtrasPresetName | 'custom' {
		if (customRoles.includes(role)) return 'custom';
		return matchingPreset(role, templates[role], presets) ?? 'custom';
	}

	function choose(role: string, choice: ExtrasPresetName | 'custom') {
		if (choice === 'custom') {
			customRoles = [...customRoles, role];
			return;
		}
		customRoles = customRoles.filter((r) => r !== role);
		onchange({ ...templates, [role]: presets[choice][role] });
	}

	function setAll(name: ExtrasPresetName) {
		customRoles = [];
		onchange(allOnPreset(presets, name));
	}
</script>

<div class="stack stack-sm" data-testid="session-extras">
	<div class="cluster">
		<span class="field-help">Set all to</span>
		<button type="button" class="chip" aria-label="Set all to Folders" onclick={() => setAll('folders')} {disabled}>
			Folders
		</button>
		<button type="button" class="chip" aria-label="Set all to Suffix" onclick={() => setAll('suffix')} {disabled}>
			Suffix
		</button>
	</div>
	<p class="field-help">
		Folders puts each kind in its own folder in the {mediaType === 'tv' ? 'show' : 'film'}'s folder. Suffix names the
		file with Plex's ending instead{mediaType === 'tv'
			? ', in the show folder'
			: ', which Plex only reads when the folder holds one movie file; use folders when you keep several versions'}.
		{#if !hasTranscodePreset}
			Without a transcode preset these paths end with no extension, which Plex does not read; add one in a Custom
			template (such as <code>.mkv</code>) if a player needs it.
		{/if}
	</p>
	{#each roles as role (role)}
		{@const choice = choiceOf(role)}
		{@const label = extraRoleLabel(role) ?? role}
		<div class="field" data-testid={`extras-row-${role}`}>
			<FieldLabel {label} docsId={FIELD_IDS.extras} />
			<div class="cluster" role="group" aria-label={`${label} template`}>
				{#each CHOICES as c (c.value)}
					<button
						type="button"
						class="chip"
						aria-pressed={choice === c.value}
						onclick={() => choose(role, c.value)}
						{disabled}
					>
						{c.label}
					</button>
				{/each}
			</div>
			<OutputPathField
				id={`sb-extras-${role}`}
				value={templates[role]}
				{mediaType}
				scope="extra"
				has_transcode_preset={hasTranscodePreset}
				disabled={disabled || choice !== 'custom'}
				onchange={(v) => onchange({ ...templates, [role]: v })}
			/>
		</div>
	{/each}
</div>
