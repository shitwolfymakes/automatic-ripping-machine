import { describe, it, expect } from 'vitest';
import { createJob } from '../../__fixtures__/job';
import { createIsoDrive } from '../../__fixtures__/drive';
import { buildMetadataFields, type MetadataField } from '../fields';

function fieldLabels(fields: MetadataField[]): string[] {
	return fields.filter((f) => !f.empty).map((f) => f.label);
}

function findField(fields: MetadataField[], label: string): MetadataField | undefined {
	return fields.find((f) => f.label === label);
}

describe('Rip method row', () => {
	it.each([
		['auto', 'per_title', 'Per title (Auto)'],
		['auto', 'mkv_all', 'Full disc (Auto)'],
		['per_title', 'per_title', 'Per title'],
		['mkv_all', 'mkv_all', 'Full disc']
	] as const)('a %s job that ran %s reads %s', (rip_method, rip_invocation, expected) => {
		const fields = buildMetadataFields(createJob({ status: 'ripped', rip_method, rip_invocation }));
		expect(findField(fields, 'Rip method')?.value).toBe(expected);
	});

	it('is absent before Start and for a job that never chose', () => {
		expect(findField(buildMetadataFields(createJob({ status: 'awaiting_review' })), 'Rip method')).toBeUndefined();
		expect(
			findField(buildMetadataFields(createJob({ status: 'ripped', rip_method: null })), 'Rip method')
		).toBeUndefined();
	});

	it('sits after the drive', () => {
		const labels = fieldLabels(
			buildMetadataFields(createJob({ status: 'ripped', rip_method: 'auto', rip_invocation: 'mkv_all' }))
		);
		expect(labels.indexOf('Rip method')).toBe(labels.indexOf('Drive') + 1);
	});
});

describe('buildMetadataFields', () => {
	describe('always-present fields', () => {
		it('includes base fields for any job', () => {
			const fields = buildMetadataFields(createJob());
			const labels = fieldLabels(fields);
			expect(labels).toContain('Disc Type');
			expect(labels).toContain('Status');
			expect(labels).toContain('Year');
			expect(labels).toContain('State');
		});

		it('Disc Type uses discTypeLabel', () => {
			const fields = buildMetadataFields(createJob({ disc_type: 'bluray' }));
			expect(findField(fields, 'Disc Type')?.value).toBe('Blu-ray');
		});

		it('Status shows the proper-cased status label', () => {
			const fields = buildMetadataFields(createJob({ status: 'ripped' }));
			expect(findField(fields, 'Status')?.value).toBe('Ripped');
		});

		it('Year shows the numeric year as a string', () => {
			const fields = buildMetadataFields(createJob({ year: 2025 }));
			expect(findField(fields, 'Year')?.value).toBe('2025');
		});

		it('Year shows dash when null', () => {
			const fields = buildMetadataFields(createJob({ year: null }));
			expect(findField(fields, 'Year')?.value).toBe('-');
		});
	});

	describe('rip progress', () => {
		it('includes a Tracks field when rip_progress is present', () => {
			const fields = buildMetadataFields(
				createJob({
					rip_progress: {
						tracks_total: 8,
						tracks_done: 3,
						tracks_failed: 0,
						current_track_id: null,
						current_track_index: null
					}
				})
			);
			expect(findField(fields, 'Tracks')?.value).toBe('3 / 8');
		});

		it('omits Tracks when rip_progress is null', () => {
			const fields = buildMetadataFields(createJob({ rip_progress: null }));
			expect(findField(fields, 'Tracks')).toBeUndefined();
		});
	});

	describe('state field based on job status', () => {
		it('shows In progress for active jobs', () => {
			const fields = buildMetadataFields(createJob({ status: 'ripping' }));
			expect(findField(fields, 'State')?.value).toBe('In progress');
		});

		it('shows Finished for failed jobs', () => {
			const fields = buildMetadataFields(createJob({ status: 'failed' }));
			expect(findField(fields, 'State')?.value).toBe('Finished');
		});

		it('shows Waiting for session for an idle ripped job', () => {
			const fields = buildMetadataFields(createJob({ status: 'ripped', transcode_progress: null }));
			expect(findField(fields, 'State')?.value).toBe('Waiting for session');
			const partial = buildMetadataFields(createJob({ status: 'ripped_partial', transcode_progress: null }));
			expect(findField(partial, 'State')?.value).toBe('Waiting for session');
		});

		it('does not say Waiting for session when a session is parked on the job', () => {
			const fields = buildMetadataFields(
				createJob({ status: 'ripped', transcode_progress: null, parked_session_ids: ['ses_movies'] }),
				null,
				new Map([['ses_movies', 'Movies']])
			);
			expect(findField(fields, 'State')?.value).toBe('Waiting');
			expect(findField(fields, 'Session')?.value).toBe('Movies, waiting');
		});

		it('says the parked session waits on transcoding while it is switched off', () => {
			const fields = buildMetadataFields(
				createJob({ status: 'ripped', transcode_progress: null, parked_session_ids: ['ses_movies'] }),
				null,
				new Map([['ses_movies', 'Movies']]),
				false
			);
			expect(findField(fields, 'Session')?.value).toBe(
				'Movies: Transcoding is currently unavailable. Please enable to resume.'
			);
		});

		it('shows Waiting for identity for a ripped placeholder disc', () => {
			const fields = buildMetadataFields(createJob({ status: 'ripped_awaiting_identify', transcode_progress: null }));
			expect(findField(fields, 'State')?.value).toBe('Waiting for identity');
		});

		it('shows In progress for a ripped job that is transcoding', () => {
			const fields = buildMetadataFields(
				createJob({
					status: 'ripped',
					transcode_progress: { state: 'transcoding', tasks_total: 1, tasks_done: 0, tasks_failed: 0, percent: 5 }
				})
			);
			expect(findField(fields, 'State')?.value).toBe('In progress');
		});
	});

	describe('padding to multiple of 4', () => {
		it('total length is a multiple of 4', () => {
			const fields = buildMetadataFields(createJob());
			expect(fields.length % 4).toBe(0);
		});

		it('padded fields have empty=true with blank label/value', () => {
			const fields = buildMetadataFields(createJob());
			const empties = fields.filter((f) => f.empty);
			for (const e of empties) {
				expect(e.label).toBe('');
				expect(e.value).toBe('');
			}
		});

		it('content fields do not have empty=true', () => {
			const fields = buildMetadataFields(createJob());
			const content = fields.filter((f) => !f.empty);
			expect(content.length).toBeGreaterThan(0);
			for (const f of content) {
				expect(f.label).not.toBe('');
			}
		});
	});
});

describe('buildMetadataFields — drive + crash', () => {
	it('includes the drive id', () => {
		const fields = buildMetadataFields(createJob({ drive_id: 'drv_ABC' }));
		const drive = fields.find((f) => f.label === 'Drive');
		expect(drive?.value).toBe('drv_ABC');
	});

	it('names the drive from its dashboard record, retired ones included', () => {
		const drives = { drv_ABC: createIsoDrive('Done.iso', 'iso', { retired: true }) };
		const fields = buildMetadataFields(createJob({ drive_id: 'drv_ABC' }), drives);
		expect(findField(fields, 'Drive')?.value).toBe('Done.iso');
	});

	it('flags resumed_from_crash when true', () => {
		const fields = buildMetadataFields(createJob({ resumed_from_crash: true }));
		expect(fields.some((f) => f.label === 'Recovery' && f.value === 'Resumed from crash')).toBe(true);
	});

	it('omits the recovery field when not resumed', () => {
		const fields = buildMetadataFields(createJob({ resumed_from_crash: false }));
		expect(fields.some((f) => f.label === 'Recovery')).toBe(false);
	});
});

describe('buildMetadataFields session', () => {
	it('adds a Session field when a session is parked', () => {
		const fields = buildMetadataFields(
			createJob({ status: 'awaiting_review', parked_session_ids: ['ses_a'] }),
			null,
			new Map([['ses_a', 'Plex 1080p']])
		);
		expect(findField(fields, 'Session')?.value).toBe('Plex 1080p, applies when the rip finishes');
	});
});

describe('buildMetadataFields padding', () => {
	it('adds no empty cells when the field count is already a multiple of 4', () => {
		const fields = buildMetadataFields(createJob({ resumed_from_crash: true, disc_number: 1, disc_total: 2 }));
		expect(fields).toHaveLength(8);
		expect(fields.some((f) => f.empty)).toBe(false);
	});

	it('pads with empty cells up to a multiple of 4', () => {
		const fields = buildMetadataFields(createJob());
		expect(fields).toHaveLength(8);
		expect(fields.filter((f) => f.empty)).toHaveLength(3);
	});
});
