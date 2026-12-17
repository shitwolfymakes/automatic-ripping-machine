import type { DriveKind, RipMethod } from '$lib/types/api.gen';

/**
 * Reads a whole number from a settings input: null when the input is blank,
 * undefined when it is not a number or falls outside min..max.
 */
function parseWholeNumber(
	raw: string | number | null | undefined,
	min: number,
	max: number
): number | null | undefined {
	// bind:value on a number input can hand us a number; String() it before
	// trimming.
	const trimmed = String(raw ?? '').trim();
	if (trimmed === '') return null;
	const parsed = parseInt(trimmed, 10);
	if (isNaN(parsed) || parsed < min || parsed > max) return undefined;
	return parsed;
}

/** The lowest rip speed the drive settings accept. */
const RIP_SPEED_MIN = 1;

/** The highest rip speed the drive settings accept. */
const RIP_SPEED_MAX = 99;

/**
 * The rip speed to save: the speed, null to clear it (max speed), or
 * undefined when the input is not a valid speed.
 */
export function parseRipSpeed(raw: string | number | null | undefined): number | null | undefined {
	return parseWholeNumber(raw, RIP_SPEED_MIN, RIP_SPEED_MAX);
}

/** A parsed prescan override: the value to store and whether it was the default. */
interface PrescanInput {
	value: number | null;
	matchesDefault: boolean;
}

/**
 * The prescan override to save, or undefined when the input is not a valid
 * number in range. A value equal to the global default is stored as null, so
 * the drive keeps following the default.
 */
export function parsePrescanInput(
	raw: string | number | null | undefined,
	range: { min: number; max: number },
	globalDefault: number | undefined
): PrescanInput | undefined {
	const parsed = parseWholeNumber(raw, range.min, range.max);
	if (parsed === undefined) return undefined;
	if (parsed !== null && parsed === globalDefault) return { value: null, matchesDefault: true };
	return { value: parsed, matchesDefault: false };
}

/** The text a number input shows for a stored number: blank when there is none. */
export function numberInputText(value: number | null | undefined): string {
	return value != null ? String(value) : '';
}

/** The drive fields that hold a prescan override. */
export type PrescanKey = 'prescan_timeout' | 'scan_idle_timeout_seconds';

/** One prescan override input: the drive field it edits and how it is shown. */
export interface PrescanField {
	key: PrescanKey;
	label: string;
	unit: string;
	min: number;
	max: number;
	tooltip: string;
}

/**
 * The prescan override inputs, in display order. An empty input means the
 * drive follows the default.
 */
export const PRESCAN_FIELDS: readonly PrescanField[] = [
	{
		key: 'prescan_timeout',
		label: 'Scan time limit',
		unit: 's',
		min: 30,
		max: 3600,
		tooltip:
			'The longest a scan may run in total, even while MakeMKV keeps printing output. The host-wide disc read limit (25 minutes unless changed) stops it sooner when that is shorter'
	},
	{
		key: 'scan_idle_timeout_seconds',
		label: 'Scan idle limit',
		unit: 's',
		min: 30,
		max: 3600,
		tooltip: 'How long MakeMKV may print nothing before the scan is abandoned. It cannot exceed the scan time limit'
	}
];

/** The text each prescan input shows for a drive: blank when it has no override. */
export function prescanInputTexts(d: { [K in PrescanKey]?: number | null } | undefined): Record<PrescanKey, string> {
	return {
		prescan_timeout: numberInputText(d?.prescan_timeout),
		scan_idle_timeout_seconds: numberInputText(d?.scan_idle_timeout_seconds)
	};
}

/** The global rip settings a drive with no override of its own follows. */
export interface GlobalRipSettings {
	rip_method: RipMethod;
	rip_end_on_completion_message: boolean;
}

/** The rip method's names, shared by the drive card and the job page. */
export const RIP_METHOD_LABELS: Record<RipMethod, string> = {
	auto: 'Auto',
	mkv_all: 'Always full disc',
	per_title: 'Always per title'
};

/** The methods in the order their select lists them. */
export const RIP_METHODS = Object.keys(RIP_METHOD_LABELS) as RipMethod[];

/** The method a drive with none of its own uses (the backend's `resolve_rip_method`): the global one, but a disc
 *  image or folder reads with auto where that is the whole disc. */
export function defaultRipMethod(kind: DriveKind | undefined, global: RipMethod): RipMethod {
	return kind === 'virtual' && global === 'mkv_all' ? 'auto' : global;
}

/** The select value for a drive's stored rip method: '' when the drive follows the global. */
export function ripMethodChoice(value: RipMethod | null | undefined): '' | RipMethod {
	return value ?? '';
}

/** The rip method to save for a select value: null clears it, so the drive follows the global. */
export function parseRipMethodChoice(choice: string): RipMethod | null {
	return RIP_METHODS.find((m) => m === choice) ?? null;
}

/** The value of the on/off/default select for a nullable boolean override: '' when the drive follows the global. */
export type OverrideChoice = '' | 'on' | 'off';

/** The select value for a drive's stored override. */
export function overrideChoice(value: boolean | null | undefined): OverrideChoice {
	if (value == null) return '';
	return value ? 'on' : 'off';
}

/** The override to save for a select value: null clears it, so the drive follows the global. */
export function parseOverrideChoice(choice: string): boolean | null {
	if (choice === '') return null;
	return choice === 'on';
}

/** The "On"/"Off" a select's Default option names for the global value. */
export function onOffLabel(value: boolean): 'On' | 'Off' {
	return value ? 'On' : 'Off';
}

/** The drive settings fields, the friendly name and 4K setting included, in the field docs registry. */
export const FIELD_IDS = {
	name: 'form.drive.name',
	default_session: 'form.drive.default_session',
	rip_speed: 'form.drive.rip_speed',
	prescan_timeout: 'form.drive.prescan_timeout',
	scan_idle_timeout_seconds: 'form.drive.scan_idle_timeout_seconds',
	uhd_capable: 'form.drive.uhd_capable',
	rip_method: 'form.drive.rip_method',
	rip_end_on_completion_message: 'form.drive.rip_end_on_completion_message'
} as const satisfies Record<
	| 'name'
	| 'default_session'
	| 'rip_speed'
	| 'uhd_capable'
	| 'rip_method'
	| 'rip_end_on_completion_message'
	| PrescanKey,
	string
>;
