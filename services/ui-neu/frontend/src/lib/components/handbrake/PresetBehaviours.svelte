<script lang="ts">
	// The preset sidebar's automatic-changes block: the two behaviour selects,
	// each Inherit (the Settings > Transcoding value) or a choice for this
	// preset, and the read-only list of base presets per encoder family. The
	// CPU base is the preset's own base preset; the others are stored and
	// follow it, so they are shown, not edited.
	import FieldLabel from '$lib/components/shared/FieldLabel.svelte';
	import { behaviourSelects, type BehaviourKey } from '$lib/handbrake/behaviours';
	import { familyLabel } from '$lib/handbrake/import-review';
	import type { Draft, DraftBehaviours } from '$lib/handbrake/draft';
	import type { EncoderAvailabilityView, SettingsGroup } from '$lib/types/api.gen';

	interface Props {
		draft: Draft;
		readonly: boolean;
		group: SettingsGroup | undefined;
		config: Record<string, unknown>;
		availability: EncoderAvailabilityView[];
		onbehaviour: (key: BehaviourKey, value: string) => void;
	}

	let { draft, readonly, group, config, availability, onbehaviour }: Props = $props();

	const selects = $derived(behaviourSelects(group, config));
	const bases = $derived(Object.entries(draft.family_bases ?? {}));
	const CONFIG_KEYS: Record<BehaviourKey, string> = {
		deinterlace: 'transcode_deinterlace',
		hw_decode: 'transcode_hw_decode'
	};
	const current = (key: BehaviourKey): string => (draft.behaviours as DraftBehaviours)[key] ?? '';
</script>

<div class="stack stack-sm" data-testid="tp-behaviours">
	<h3 class="eyebrow">Automatic changes</h3>
	{#each selects as select (select.key)}
		{@const id = `tp-${select.key}`}
		<div class="field">
			<FieldLabel for={id} label={select.label} docsId={`config.${CONFIG_KEYS[select.key]}`} />
			<select
				{id}
				data-testid={id}
				value={current(select.key)}
				disabled={readonly}
				onchange={(e) => onbehaviour(select.key, e.currentTarget.value)}
			>
				{#each select.options as option (option.value)}
					<option value={option.value}>{option.label}</option>
				{/each}
			</select>
		</div>
	{/each}
</div>

{#if bases.length > 0}
	<div class="stack stack-sm">
		<h3 class="eyebrow">Base preset per encoder</h3>
		<ul class="stack stack-sm" data-testid="tp-family-bases">
			<li class="cluster">
				<span class="field-help">CPU</span>
				<span>{draft.preset_ref ?? 'None (HandBrake defaults)'}</span>
			</li>
			{#each bases as [family, name] (family)}
				<li class="cluster">
					<span class="field-help">{familyLabel(family, availability)}</span>
					<span>{name}</span>
				</li>
			{/each}
		</ul>
	</div>
{/if}
