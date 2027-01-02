import type { ContrastFailure } from '../contrast-audit';

/**
 * The token pairs that fail the contrast floor today, per built-in scheme,
 * exactly as `auditScheme` reports them. The list only shrinks: a pair that
 * starts passing is removed here, and a new failure is fixed, not listed.
 * Default (`blue`) and `okabe-ito` have no entry because they must pass.
 */
export const KNOWN_FAILURES: Record<string, ContrastFailure[]> = {
	sunset: [{ mode: 'dark', pair: 'border-field on surface-raised', ratio: 3 }],
	'stealth-ops': [
		{ mode: 'dark', pair: 'on-primary on primary', ratio: 3.76 },
		{ mode: 'dark', pair: 'on-info on info', ratio: 3.76 }
	],
	'synth-retro': [
		{ mode: 'dark', pair: 'on-primary on primary', ratio: 3.78 },
		{ mode: 'dark', pair: 'on-info on info', ratio: 3.78 }
	],
	'synth-retro-v2': [
		{ mode: 'dark', pair: 'on-primary on primary', ratio: 3.78 },
		{ mode: 'dark', pair: 'on-info on info', ratio: 3.78 }
	],
	'research-outpost': [
		{ mode: 'dark', pair: 'on-primary on primary', ratio: 2.8 },
		{ mode: 'dark', pair: 'on-info on info', ratio: 2.8 }
	],
	coffee: [
		{ mode: 'dark', pair: 'text-faint on surface-raised', ratio: 3.88 },
		{ mode: 'dark', pair: 'danger-text on surface-raised', ratio: 4.44 },
		{ mode: 'dark', pair: 'on-primary on primary', ratio: 4.11 },
		{ mode: 'dark', pair: 'on-info on info', ratio: 4.11 },
		{ mode: 'dark', pair: 'text-muted on disabled-fill', ratio: 4.18 }
	],
	'royal-archive': [
		{ mode: 'dark', pair: 'btn-pressed-label on btn-pressed-fill over surface', ratio: 4.43 },
		{ mode: 'dark', pair: 'btn-pressed-label on btn-pressed-fill over surface-raised', ratio: 3.93 }
	],
	royale: [
		{ mode: 'dark', pair: 'on-primary on primary', ratio: 3.98 },
		{ mode: 'dark', pair: 'on-info on info', ratio: 3.98 }
	],
	craft: [
		{ mode: 'dark', pair: 'text-muted on surface-raised', ratio: 4.25 },
		{ mode: 'dark', pair: 'text-faint on surface', ratio: 4.1 },
		{ mode: 'dark', pair: 'text-faint on surface-raised', ratio: 3.41 },
		{ mode: 'dark', pair: 'danger-text on surface-raised', ratio: 3.91 },
		{ mode: 'dark', pair: 'text-muted on disabled-fill', ratio: 3.69 }
	],
	terminal: [
		{ mode: 'dark', pair: 'btn-pressed-label on btn-pressed-fill over surface', ratio: 4.39 },
		{ mode: 'dark', pair: 'btn-pressed-label on btn-pressed-fill over surface-raised', ratio: 3.9 }
	],
	forest: [
		{ mode: 'light', pair: 'on-primary on primary', ratio: 3.77 },
		{ mode: 'light', pair: 'btn-label on btn-fill over page', ratio: 4.33 },
		{ mode: 'light', pair: 'on-info on info', ratio: 3.77 },
		{ mode: 'light', pair: 'on-info-soft on info-soft over page', ratio: 4.43 },
		{ mode: 'light', pair: 'on-tag-movie on tag-movie over page', ratio: 4.43 },
		{ mode: 'light', pair: 'border-field on surface', ratio: 2.64 },
		{ mode: 'light', pair: 'border-field on surface-raised', ratio: 2.75 },
		{ mode: 'dark', pair: 'text-muted on surface-raised', ratio: 4.36 },
		{ mode: 'dark', pair: 'text-faint on surface', ratio: 4.18 },
		{ mode: 'dark', pair: 'text-faint on surface-raised', ratio: 3.49 },
		{ mode: 'dark', pair: 'danger-text on surface-raised', ratio: 4 },
		{ mode: 'dark', pair: 'on-primary on primary', ratio: 3.77 },
		{ mode: 'dark', pair: 'on-info on info', ratio: 3.77 },
		{ mode: 'dark', pair: 'text-muted on disabled-fill', ratio: 3.79 }
	],
	ocean: [
		{ mode: 'light', pair: 'on-primary on primary', ratio: 3.74 },
		{ mode: 'light', pair: 'btn-label on btn-fill over page', ratio: 4.35 },
		{ mode: 'light', pair: 'on-info on info', ratio: 3.74 },
		{ mode: 'light', pair: 'on-info-soft on info-soft over page', ratio: 4.45 },
		{ mode: 'light', pair: 'on-tag-movie on tag-movie over page', ratio: 4.45 },
		{ mode: 'light', pair: 'border-field on surface', ratio: 2.62 },
		{ mode: 'light', pair: 'border-field on surface-raised', ratio: 2.72 },
		{ mode: 'dark', pair: 'text-muted on surface', ratio: 4.19 },
		{ mode: 'dark', pair: 'text-muted on surface-raised', ratio: 3.54 },
		{ mode: 'dark', pair: 'text-faint on surface', ratio: 3.35 },
		{ mode: 'dark', pair: 'text-faint on surface-raised', ratio: 2.84 },
		{ mode: 'dark', pair: 'danger-text on surface', ratio: 3.84 },
		{ mode: 'dark', pair: 'danger-text on surface-raised', ratio: 3.25 },
		{ mode: 'dark', pair: 'on-primary on primary', ratio: 3.74 },
		{ mode: 'dark', pair: 'btn-pressed-label on btn-pressed-fill over surface-raised', ratio: 4.32 },
		{ mode: 'dark', pair: 'on-danger-soft on btn-danger-fill over surface-raised', ratio: 4.24 },
		{ mode: 'dark', pair: 'on-info on info', ratio: 3.74 },
		{ mode: 'dark', pair: 'text-muted on disabled-fill', ratio: 3.12 }
	],
	tactical: [
		{ mode: 'dark', pair: 'on-primary on primary', ratio: 3.13 },
		{ mode: 'dark', pair: 'on-info on info', ratio: 3.13 }
	],
	'nordic-frost': [
		{ mode: 'light', pair: 'text-faint on page', ratio: 4.27 },
		{ mode: 'light', pair: 'primary-text on page', ratio: 3.31 },
		{ mode: 'light', pair: 'primary-text on surface', ratio: 3.65 },
		{ mode: 'light', pair: 'primary-text on surface-raised', ratio: 3.91 },
		{ mode: 'light', pair: 'info-text on page', ratio: 3.31 },
		{ mode: 'light', pair: 'info-text on surface', ratio: 3.65 },
		{ mode: 'light', pair: 'info-text on surface-raised', ratio: 3.91 },
		{ mode: 'light', pair: 'btn-label on btn-fill over page', ratio: 3.13 },
		{ mode: 'light', pair: 'btn-label on btn-fill over surface', ratio: 3.42 },
		{ mode: 'light', pair: 'btn-label on btn-fill over surface-raised', ratio: 3.64 },
		{ mode: 'light', pair: 'on-danger-soft on btn-danger-fill over page', ratio: 4.33 },
		{ mode: 'light', pair: 'on-btn-success on btn-success', ratio: 2.72 },
		{ mode: 'light', pair: 'on-danger on danger', ratio: 2.59 },
		{ mode: 'light', pair: 'on-info-soft on info-soft over page', ratio: 3.16 },
		{ mode: 'light', pair: 'on-info-soft on info-soft over surface', ratio: 3.45 },
		{ mode: 'light', pair: 'on-info-soft on info-soft over surface-raised', ratio: 3.68 },
		{ mode: 'light', pair: 'on-tag-movie on tag-movie over page', ratio: 3.16 },
		{ mode: 'light', pair: 'on-tag-movie on tag-movie over surface', ratio: 3.45 },
		{ mode: 'light', pair: 'on-tag-movie on tag-movie over surface-raised', ratio: 3.68 },
		{ mode: 'light', pair: 'terminal-link on terminal-bg', ratio: 3.91 },
		{ mode: 'light', pair: 'on-terminal-tag-backend on terminal-tag-backend over terminal-bg', ratio: 3.68 },
		{ mode: 'light', pair: 'border-field on surface', ratio: 1.55 },
		{ mode: 'light', pair: 'border-field on surface-raised', ratio: 1.66 },
		{ mode: 'dark', pair: 'text-muted on surface', ratio: 3.96 },
		{ mode: 'dark', pair: 'text-muted on surface-raised', ratio: 3.32 },
		{ mode: 'dark', pair: 'text-faint on page', ratio: 3.94 },
		{ mode: 'dark', pair: 'text-faint on surface', ratio: 3.17 },
		{ mode: 'dark', pair: 'text-faint on surface-raised', ratio: 2.66 },
		{ mode: 'dark', pair: 'primary-text on surface-raised', ratio: 4.04 },
		{ mode: 'dark', pair: 'danger-text on surface', ratio: 3.64 },
		{ mode: 'dark', pair: 'danger-text on surface-raised', ratio: 3.05 },
		{ mode: 'dark', pair: 'info-text on surface-raised', ratio: 4.04 },
		{ mode: 'dark', pair: 'status-error-text on surface-raised', ratio: 4.44 },
		{ mode: 'dark', pair: 'btn-label on btn-fill over surface-raised', ratio: 4.27 },
		{ mode: 'dark', pair: 'btn-pressed-label on btn-pressed-fill over page', ratio: 3.76 },
		{ mode: 'dark', pair: 'btn-pressed-label on btn-pressed-fill over surface', ratio: 3.33 },
		{ mode: 'dark', pair: 'btn-pressed-label on btn-pressed-fill over surface-raised', ratio: 3.04 },
		{ mode: 'dark', pair: 'on-warning-soft on btn-warning-fill over surface-raised', ratio: 4.23 },
		{ mode: 'dark', pair: 'on-danger-soft on btn-danger-fill over surface', ratio: 4.48 },
		{ mode: 'dark', pair: 'on-danger-soft on btn-danger-fill over surface-raised', ratio: 3.85 },
		{ mode: 'dark', pair: 'on-info-soft on info-soft over surface', ratio: 4.02 },
		{ mode: 'dark', pair: 'on-info-soft on info-soft over surface-raised', ratio: 3.43 },
		{ mode: 'dark', pair: 'on-tag-movie on tag-movie over surface', ratio: 4.02 },
		{ mode: 'dark', pair: 'on-tag-movie on tag-movie over surface-raised', ratio: 3.43 },
		{ mode: 'dark', pair: 'text-muted on disabled-fill', ratio: 2.91 },
		{ mode: 'dark', pair: 'border-field on surface-raised', ratio: 2.56 }
	],
	'solarized-dark': [
		{ mode: 'dark', pair: 'text-muted on surface-raised', ratio: 4.3 },
		{ mode: 'dark', pair: 'text-faint on surface', ratio: 4.1 },
		{ mode: 'dark', pair: 'text-faint on surface-raised', ratio: 3.45 },
		{ mode: 'dark', pair: 'primary-text on surface-raised', ratio: 4.08 },
		{ mode: 'dark', pair: 'danger-text on surface-raised', ratio: 3.95 },
		{ mode: 'dark', pair: 'info-text on surface-raised', ratio: 4.08 },
		{ mode: 'dark', pair: 'on-primary on primary', ratio: 3.68 },
		{ mode: 'dark', pair: 'on-info on info', ratio: 3.68 },
		{ mode: 'dark', pair: 'on-info-soft on info-soft over surface', ratio: 4.29 },
		{ mode: 'dark', pair: 'on-info-soft on info-soft over surface-raised', ratio: 3.65 },
		{ mode: 'dark', pair: 'on-tag-movie on tag-movie over surface', ratio: 4.29 },
		{ mode: 'dark', pair: 'on-tag-movie on tag-movie over surface-raised', ratio: 3.65 },
		{ mode: 'dark', pair: 'text-muted on disabled-fill', ratio: 3.75 },
		{ mode: 'dark', pair: 'border-field on surface-raised', ratio: 2.52 }
	],
	blockbuster: [
		{ mode: 'dark', pair: 'text-muted on surface', ratio: 4.28 },
		{ mode: 'dark', pair: 'text-muted on surface-raised', ratio: 3.69 },
		{ mode: 'dark', pair: 'text-faint on page', ratio: 4.13 },
		{ mode: 'dark', pair: 'text-faint on surface', ratio: 3.43 },
		{ mode: 'dark', pair: 'text-faint on surface-raised', ratio: 2.96 },
		{ mode: 'dark', pair: 'danger-text on surface', ratio: 3.93 },
		{ mode: 'dark', pair: 'danger-text on surface-raised', ratio: 3.39 },
		{ mode: 'dark', pair: 'btn-pressed-label on btn-pressed-fill over page', ratio: 3.27 },
		{ mode: 'dark', pair: 'btn-pressed-label on btn-pressed-fill over surface', ratio: 3.03 },
		{ mode: 'dark', pair: 'btn-pressed-label on btn-pressed-fill over surface-raised', ratio: 2.74 },
		{ mode: 'dark', pair: 'on-danger-soft on btn-danger-fill over surface-raised', ratio: 4.49 },
		{ mode: 'dark', pair: 'text-muted on disabled-fill', ratio: 3.29 }
	],
	'vcr-osd': [
		{ mode: 'dark', pair: 'text-faint on surface', ratio: 3.99 },
		{ mode: 'dark', pair: 'text-faint on surface-raised', ratio: 3.71 },
		{ mode: 'dark', pair: 'danger-text on surface-raised', ratio: 4.25 },
		{ mode: 'dark', pair: 'btn-pressed-label on btn-pressed-fill over page', ratio: 3.27 },
		{ mode: 'dark', pair: 'btn-pressed-label on btn-pressed-fill over surface', ratio: 3.16 },
		{ mode: 'dark', pair: 'btn-pressed-label on btn-pressed-fill over surface-raised', ratio: 2.84 },
		{ mode: 'dark', pair: 'text-muted on disabled-fill', ratio: 4.3 },
		{ mode: 'dark', pair: 'border-field on surface-raised', ratio: 2.85 }
	],
	glass: [
		{ mode: 'dark', pair: 'text-faint on surface-raised', ratio: 4.27 },
		{ mode: 'dark', pair: 'on-primary on primary', ratio: 2.98 },
		{ mode: 'dark', pair: 'on-info on info', ratio: 2.98 }
	],
	violet: [
		{ mode: 'light', pair: 'text-faint on page', ratio: 4.49 },
		{ mode: 'dark', pair: 'text-faint on surface-raised', ratio: 4.04 },
		{ mode: 'dark', pair: 'on-info-soft on info-soft over surface-raised', ratio: 4.49 },
		{ mode: 'dark', pair: 'on-tag-movie on tag-movie over surface-raised', ratio: 4.49 },
		{ mode: 'dark', pair: 'text-muted on disabled-fill', ratio: 4.41 },
		{ mode: 'dark', pair: 'border-field on surface-raised', ratio: 2.85 }
	],
	'retro-console': [
		{ mode: 'light', pair: 'text-faint on page', ratio: 3.53 },
		{ mode: 'light', pair: 'text-faint on surface', ratio: 4.2 },
		{ mode: 'light', pair: 'danger-text on page', ratio: 4.39 },
		{ mode: 'light', pair: 'status-error-text on page', ratio: 4.39 },
		{ mode: 'light', pair: 'btn-label on btn-fill over page', ratio: 4.13 },
		{ mode: 'light', pair: 'btn-pressed-label on btn-pressed-fill over page', ratio: 3.99 },
		{ mode: 'light', pair: 'on-warning-soft on btn-warning-fill over page', ratio: 4.43 },
		{ mode: 'light', pair: 'on-danger-soft on btn-danger-fill over page', ratio: 3.63 },
		{ mode: 'light', pair: 'on-danger-soft on btn-danger-fill over surface', ratio: 4.26 },
		{ mode: 'light', pair: 'on-info-soft on info-soft over page', ratio: 4.24 },
		{ mode: 'light', pair: 'on-tag-movie on tag-movie over page', ratio: 4.24 },
		{ mode: 'dark', pair: 'text-faint on surface-raised', ratio: 3.86 },
		{ mode: 'dark', pair: 'primary-text on surface-raised', ratio: 4.5 },
		{ mode: 'dark', pair: 'danger-text on surface-raised', ratio: 4.43 },
		{ mode: 'dark', pair: 'info-text on surface-raised', ratio: 4.5 },
		{ mode: 'dark', pair: 'on-info-soft on info-soft over surface-raised', ratio: 4.27 },
		{ mode: 'dark', pair: 'on-tag-movie on tag-movie over surface-raised', ratio: 4.27 },
		{ mode: 'dark', pair: 'text-muted on disabled-fill', ratio: 4.17 },
		{ mode: 'dark', pair: 'border-field on surface-raised', ratio: 2.7 }
	],
	'hollywood-video-v2': [{ mode: 'dark', pair: 'text-faint on surface-raised', ratio: 4.47 }],
	'dracula-pro': [
		{ mode: 'dark', pair: 'text-faint on surface', ratio: 4.49 },
		{ mode: 'dark', pair: 'text-faint on surface-raised', ratio: 3.74 },
		{ mode: 'dark', pair: 'danger-text on surface-raised', ratio: 4.28 },
		{ mode: 'dark', pair: 'btn-pressed-label on btn-pressed-fill over surface-raised', ratio: 4.06 },
		{ mode: 'dark', pair: 'text-muted on disabled-fill', ratio: 4.04 }
	],
	gaming: [
		{ mode: 'dark', pair: 'on-primary on primary', ratio: 4.2 },
		{ mode: 'dark', pair: 'on-info on info', ratio: 4.2 }
	],
	rose: [
		{ mode: 'light', pair: 'text-faint on page', ratio: 4.45 },
		{ mode: 'light', pair: 'btn-label on btn-fill over page', ratio: 4.38 },
		{ mode: 'dark', pair: 'text-muted on surface', ratio: 3.65 },
		{ mode: 'dark', pair: 'text-muted on surface-raised', ratio: 3.2 },
		{ mode: 'dark', pair: 'text-faint on surface', ratio: 2.92 },
		{ mode: 'dark', pair: 'text-faint on surface-raised', ratio: 2.56 },
		{ mode: 'dark', pair: 'primary-text on surface', ratio: 3.5 },
		{ mode: 'dark', pair: 'primary-text on surface-raised', ratio: 3.07 },
		{ mode: 'dark', pair: 'danger-text on surface', ratio: 3.35 },
		{ mode: 'dark', pair: 'danger-text on surface-raised', ratio: 2.94 },
		{ mode: 'dark', pair: 'info-text on surface', ratio: 3.5 },
		{ mode: 'dark', pair: 'info-text on surface-raised', ratio: 3.07 },
		{ mode: 'dark', pair: 'status-transcoding-text on surface-raised', ratio: 4.4 },
		{ mode: 'dark', pair: 'status-error-text on surface-raised', ratio: 4.28 },
		{ mode: 'dark', pair: 'on-warning-soft on btn-warning-fill over surface-raised', ratio: 4.23 },
		{ mode: 'dark', pair: 'on-danger-soft on btn-danger-fill over surface', ratio: 4.1 },
		{ mode: 'dark', pair: 'on-danger-soft on btn-danger-fill over surface-raised', ratio: 3.65 },
		{ mode: 'dark', pair: 'on-info-soft on info-soft over surface', ratio: 3.26 },
		{ mode: 'dark', pair: 'on-info-soft on info-soft over surface-raised', ratio: 2.9 },
		{ mode: 'dark', pair: 'on-tag-movie on tag-movie over surface', ratio: 3.26 },
		{ mode: 'dark', pair: 'on-tag-movie on tag-movie over surface-raised', ratio: 2.9 },
		{ mode: 'dark', pair: 'text-muted on disabled-fill', ratio: 2.89 },
		{ mode: 'dark', pair: 'border-field on surface', ratio: 2.39 },
		{ mode: 'dark', pair: 'border-field on surface-raised', ratio: 2.09 }
	],
	'winamp-97': [
		{ mode: 'dark', pair: 'text-faint on surface-raised', ratio: 4.02 },
		{ mode: 'dark', pair: 'btn-pressed-label on btn-pressed-fill over page', ratio: 4.22 },
		{ mode: 'dark', pair: 'btn-pressed-label on btn-pressed-fill over surface', ratio: 3.57 },
		{ mode: 'dark', pair: 'btn-pressed-label on btn-pressed-fill over surface-raised', ratio: 3.23 },
		{ mode: 'dark', pair: 'text-muted on disabled-fill', ratio: 4.34 }
	]
};
