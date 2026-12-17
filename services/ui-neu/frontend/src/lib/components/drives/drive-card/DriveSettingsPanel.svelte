<script lang="ts">
	import { errorMessage } from '$lib/utils/errors';
	import { sessionOptionLabel } from '$lib/sessions/routes';
	import type { DriveView as Drive, DriveUpdateRequest, SessionView } from '$lib/types/api.gen';
	import { updateDrive } from '$lib/api/drives';
	import {
		FIELD_IDS,
		numberInputText,
		onOffLabel,
		overrideChoice,
		parseOverrideChoice,
		parsePrescanInput,
		parseRipMethodChoice,
		parseRipSpeed,
		PRESCAN_FIELDS,
		prescanInputTexts,
		defaultRipMethod,
		RIP_METHOD_LABELS,
		RIP_METHODS,
		ripMethodChoice,
		type GlobalRipSettings,
		type PrescanField,
		type PrescanKey
	} from '$lib/drives/settings';
	import SlideOver from '../../shared/SlideOver.svelte';
	import FieldLabel from '../../shared/FieldLabel.svelte';

	interface Props {
		/** The drive whose settings the panel edits. */
		drive: Drive;
		/** Whether the slide-over is open. Bindable: Escape in a field closes it. */
		open?: boolean;
		/** The default session picker's choices. */
		sessions: SessionView[];
		/** The global prescan defaults, shown as the inputs' placeholders. */
		globalDefaults?: Partial<Record<PrescanKey, number>>;
		/** The global rip settings, named by each rip override's Default option. */
		globalRip?: GlobalRipSettings;
		/** Called after a setting is saved. */
		onupdate?: () => void | Promise<void>;
	}

	let {
		drive,
		open = $bindable(false),
		sessions,
		globalDefaults = {},
		globalRip = { rip_method: 'mkv_all', rip_end_on_completion_message: false },
		onupdate
	}: Props = $props();

	// The select settings, each saved on change with its own saving flag and error line.
	type SelectSetting = 'defaultSession' | 'ripMethod' | 'endOnCompletion';
	let saving = $state<Record<SelectSetting, boolean>>({
		defaultSession: false,
		ripMethod: false,
		endOnCompletion: false
	});
	let saveErrors = $state<Record<SelectSetting, string | null>>({
		defaultSession: null,
		ripMethod: null,
		endOnCompletion: null
	});
	let speedInput = $state('');
	let savingSpeed = $state(false);
	let savingPrescan = $state(false);

	// Prescan override inputs - empty string means "use global default"
	let prescanInputs = $state<Record<PrescanKey, string>>(prescanInputTexts(undefined));

	// Sync server values to inputs when settings panel closes
	$effect.pre(() => {
		if (!open) prescanInputs = prescanInputTexts(drive);
	});

	async function savePrescanField(field: PrescanField) {
		const parsed = parsePrescanInput(prescanInputs[field.key], field, globalDefaults[field.key]);
		if (!parsed) return;
		if (parsed.matchesDefault) prescanInputs[field.key] = '';
		if (parsed.value === (drive[field.key] ?? null)) return;

		savingPrescan = true;
		try {
			await updateDrive(drive.id, { [field.key]: parsed.value });
			onupdate?.();
		} catch {
			prescanInputs[field.key] = numberInputText(drive[field.key]);
		} finally {
			savingPrescan = false;
		}
	}

	$effect.pre(() => {
		const serverValue = numberInputText(drive.rip_speed);
		if (!open) {
			speedInput = serverValue;
		}
	});

	async function saveSpeed() {
		const newSpeed = parseRipSpeed(speedInput);
		if (newSpeed === undefined || newSpeed === (drive.rip_speed ?? null)) return;

		savingSpeed = true;
		try {
			await updateDrive(drive.id, { rip_speed: newSpeed });
			onupdate?.();
		} catch {
			// revert input on failure
			speedInput = numberInputText(drive.rip_speed);
		} finally {
			savingSpeed = false;
		}
	}

	function onSpeedKeydown(e: KeyboardEvent) {
		if (e.key === 'Enter') {
			(e.target as HTMLInputElement).blur();
		}
		if (e.key === 'Escape') {
			speedInput = numberInputText(drive.rip_speed);
			open = false;
		}
	}

	async function saveSetting(setting: SelectSetting, update: DriveUpdateRequest, failure: string) {
		saving[setting] = true;
		saveErrors[setting] = null;
		try {
			await updateDrive(drive.id, update);
			onupdate?.();
		} catch (e) {
			saveErrors[setting] = errorMessage(e, failure);
		} finally {
			saving[setting] = false;
		}
	}

	const saveRipMethod = (choice: string) =>
		saveSetting('ripMethod', { rip_method: parseRipMethodChoice(choice) }, 'Failed to save the setting');
	const saveEndOnCompletion = (choice: string) =>
		saveSetting(
			'endOnCompletion',
			{ rip_end_on_completion_message: parseOverrideChoice(choice) },
			'Failed to save the setting'
		);
	const saveDefaultSession = (value: string) =>
		saveSetting('defaultSession', { default_session_id: value || null }, 'Failed to set default session');
</script>

<SlideOver bind:open title="{drive.display_name || drive.device_path || 'Drive'} settings" width="max-w-md">
	<div class="flex flex-col gap-5 drive-card-settings-body">
		<div class="field">
			<FieldLabel for="default-session-{drive.id}" label="Default session" docsId={FIELD_IDS.default_session} />
			<select
				id="default-session-{drive.id}"
				data-testid="drive-default-session"
				value={drive.default_session_id ?? ''}
				onchange={(e) => saveDefaultSession((e.currentTarget as HTMLSelectElement).value)}
				disabled={saving.defaultSession}
			>
				<option value="">- none -</option>
				{#each sessions as s (s.id)}
					<option value={s.id}>{sessionOptionLabel(s)}</option>
				{/each}
			</select>
			<p class="field-help">Auto-applied to auto-mode rips on this drive.</p>
			{#if saveErrors.defaultSession}
				<p class="field-error" data-testid="drive-default-session-error">{saveErrors.defaultSession}</p>
			{/if}
		</div>

		<div class="field">
			<div class="flex items-center justify-between gap-2">
				<FieldLabel for="rip-speed-{drive.id}" label="Rip Speed" docsId={FIELD_IDS.rip_speed} />
				<input
					id="rip-speed-{drive.id}"
					type="number"
					min="1"
					max="99"
					bind:value={speedInput}
					onblur={saveSpeed}
					onkeydown={onSpeedKeydown}
					disabled={savingSpeed}
					class="drive-card-number-input"
				/>
			</div>
			<p class="field-help">Empty = max speed. Lower values help with read errors on problematic discs.</p>
		</div>

		<div class="field">
			<FieldLabel for="rip-method-{drive.id}" label="Rip method" docsId={FIELD_IDS.rip_method} />
			<select
				id="rip-method-{drive.id}"
				data-testid="drive-rip-method"
				value={ripMethodChoice(drive.rip_method)}
				onchange={(e) => saveRipMethod((e.currentTarget as HTMLSelectElement).value)}
				disabled={saving.ripMethod}
			>
				<option value="">Default ({RIP_METHOD_LABELS[defaultRipMethod(drive.kind, globalRip.rip_method)]})</option>
				{#each RIP_METHODS as method (method)}
					<option value={method}>{RIP_METHOD_LABELS[method]}</option>
				{/each}
			</select>
			<p class="field-help">
				How MakeMKV reads a DVD or Blu-ray on this drive. Applies to the next disc inserted. Default follows the Ripping
				setting; disc images and folders use Auto in place of Always full disc.
			</p>
			{#if saveErrors.ripMethod}
				<p class="field-error" data-testid="drive-rip-method-error">{saveErrors.ripMethod}</p>
			{/if}
		</div>

		<div class="field">
			<FieldLabel
				for="end-on-completion-{drive.id}"
				label="End each title on MakeMKV's completion message"
				docsId={FIELD_IDS.rip_end_on_completion_message}
			/>
			<select
				id="end-on-completion-{drive.id}"
				data-testid="drive-end-on-completion"
				value={overrideChoice(drive.rip_end_on_completion_message)}
				onchange={(e) => saveEndOnCompletion((e.currentTarget as HTMLSelectElement).value)}
				disabled={saving.endOnCompletion}
			>
				<option value="">Default ({onOffLabel(globalRip.rip_end_on_completion_message)})</option>
				<option value="on">On</option>
				<option value="off">Off</option>
			</select>
			<p class="field-help">
				Finish each title as soon as MakeMKV reports the copy complete and the file is closed, instead of waiting for
				MakeMKV to exit. Default follows the Ripping setting.
			</p>
			{#if saveErrors.endOnCompletion}
				<p class="field-error" data-testid="drive-end-on-completion-error">{saveErrors.endOnCompletion}</p>
			{/if}
		</div>

		<div class="stack drive-card-prescan-section">
			<div class="eyebrow">Pre-scan tuning</div>
			{#each PRESCAN_FIELDS as field (field.key)}
				<div class="field">
					<div class="flex items-center justify-between gap-2">
						<FieldLabel for="prescan-{field.key}-{drive.id}" label={field.label} docsId={FIELD_IDS[field.key]}>
							{#snippet marks()}
								{#if field.unit}<span class="drive-card-unit">({field.unit})</span>{/if}
							{/snippet}
						</FieldLabel>
						<input
							id="prescan-{field.key}-{drive.id}"
							type="number"
							min={field.min}
							max={field.max}
							placeholder={numberInputText(globalDefaults[field.key])}
							value={prescanInputs[field.key]}
							oninput={(e) => (prescanInputs[field.key] = (e.target as HTMLInputElement).value)}
							onblur={() => savePrescanField(field)}
							onkeydown={(e) => {
								if (e.key === 'Enter') (e.target as HTMLInputElement).blur();
								if (e.key === 'Escape') {
									prescanInputs[field.key] = numberInputText(drive[field.key]);
									open = false;
								}
							}}
							disabled={savingPrescan}
							class="drive-card-number-input"
						/>
					</div>
					<p class="field-help">{field.tooltip}</p>
				</div>
			{/each}
		</div>
	</div>
</SlideOver>

<style>
	.drive-card-settings-body {
		font-size: 0.875rem;
	}
	.drive-card-number-input {
		width: 6rem;
		text-align: center;
	}
	/* the gap is 0.75rem - between stack-sm's 0.5rem and stack's own 1rem, so neither modifier matches
	   exactly. */
	.drive-card-prescan-section {
		gap: 0.75rem;
		border-top: 1px solid var(--color-border-strong);
		padding-top: 1rem;
	}
	.drive-card-unit {
		font-size: 0.75rem;
		color: var(--color-text-faint);
	}
</style>
