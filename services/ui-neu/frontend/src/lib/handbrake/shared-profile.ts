// A transcode preset shared between ARM installs as a file: the file's name, and what the review of an
// imported one shows. Pure functions; no I/O.

import type { EncoderAvailabilityView, SharedProfileView, TranscodePresetCreateRequest } from '$lib/types/api.gen';
import { inheritedLabels } from './behaviours';
import { initialDraft, settingsCount, showTabs } from './draft';
import { availabilityLabel } from './encoder-availability';

/** The download's name: the preset's, with anything a file system may refuse replaced. */
export function exportFileName(name: string): string {
	const safe = name.replace(/[^A-Za-z0-9._]+/g, '-').replace(/^[-.]+|[-.]+$/g, '');
	return `${safe || 'profile'}.arm-profile.json`;
}

/** The review's label and value pairs. */
export function sharedRows(
	profile: TranscodePresetCreateRequest,
	availability: EncoderAvailabilityView[]
): [string, string][] {
	const draft = initialDraft(profile);
	const rows: [string, string][] = [
		['Name', draft.name],
		['Media type', draft.media_type],
		['Encoder', availabilityLabel(availability, draft.encoder, draft.encoder)],
		['Base preset', draft.preset_ref ?? 'None'],
		['Container', draft.container],
		['HandBrake settings', String(settingsCount(draft.settings))]
	];
	return draft.extra_args ? [...rows, ['Extra args', draft.extra_args]] : rows;
}

function encoderNotes(encoder: string, availability: EncoderAvailabilityView[]): string[] {
	const found = availability.find((e) => e.id === encoder);
	if (!found || found.available) return [];
	const note = `${found.label} is not available on this ARM`;
	return [found.reason ? `${note}: ${found.reason}` : note];
}

function inheritedNotes(profile: TranscodePresetCreateRequest): string[] {
	const draft = initialDraft(profile);
	const labels = showTabs(draft) ? inheritedLabels(draft.behaviours) : [];
	return labels.length > 0 ? [`Follows this ARM's own settings: ${labels.join(', ')}`] : [];
}

/** What differs on this ARM, what was left out of the file, and what has to be fixed before saving. */
export function sharedNotes(shared: SharedProfileView, availability: EncoderAvailabilityView[]): string[] {
	return [
		...encoderNotes(shared.profile.encoder ?? '', availability),
		...inheritedNotes(shared.profile),
		...shared.warnings,
		...shared.issues.map((issue) => issue.message)
	];
}
