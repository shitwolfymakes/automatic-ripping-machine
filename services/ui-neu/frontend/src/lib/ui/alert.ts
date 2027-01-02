// A notice's tone and the icon that names it, drawn by the shared Alert.
import type { IconName } from '$lib/ui/icons/icon-names';

/** The four notice tones, each a soft box with the matching alert-* class. */
export type AlertTone = 'info' | 'warning' | 'danger' | 'success';

/** The 20px outline icon a notice draws before its title for each tone. */
export const ALERT_ICON: Record<AlertTone, IconName> = {
	info: 'info',
	warning: 'warning',
	danger: 'stop-octagon',
	success: 'check-circle'
};
