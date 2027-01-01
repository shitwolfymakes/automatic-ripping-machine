import { describe, expect, it } from 'vitest';
import { createTrack, plan } from '$lib/__fixtures__/job';
import { groupCountText, modeBadge, modeReason, ripMode, tickHeading } from '../rip-mode';

const group = (tracks: ReturnType<typeof createTrack>[]) => ({
	kept: tracks.slice(0, 1),
	families: [{ kind: 'left-out' as const, parent: tracks[0], members: tracks.slice(1) }],
	total: tracks.length,
	ripping: tracks.filter((t) => !t.excluded).length
});

describe('rip mode', () => {
	it('is what Start recorded, else what it would do', () => {
		expect(ripMode({ rip_invocation: 'per_title', rip_plan: plan('mkv_all') })).toBe('per_title');
		expect(ripMode({ rip_plan: plan('mkv_all') })).toBe('mkv_all');
		expect(ripMode({})).toBeNull();
	});

	it('names each mode, and nothing when it is not known', () => {
		expect(modeBadge({ rip_plan: plan('mkv_all') })?.text).toBe('Full disc');
		expect(modeBadge({ rip_invocation: 'per_title' })?.text).toBe('Single titles');
		expect(modeBadge({})).toBeNull();
	});

	it('heads the tick column Transcode only before a whole-disc rip', () => {
		expect(tickHeading({ rip_plan: plan('mkv_all') }, 'Include')).toBe('Transcode');
		expect(tickHeading({ rip_plan: plan('per_title') })).toBe('Rip');
		expect(tickHeading({ rip_invocation: 'mkv_all' }, 'Include')).toBe('Include');
	});
});

describe('groupCountText', () => {
	const titles = group([
		createTrack({ id: 'a', duration_seconds: 8000 }),
		createTrack({ id: 'b', duration_seconds: 300, excluded: true }),
		createTrack({ id: 'c', duration_seconds: 8000, excluded: true, unrippable: true }),
		createTrack({ id: 'd', duration_seconds: null, excluded: true })
	]);

	it('counts the ticked titles when only they rip', () => {
		expect(groupCountText(titles, { rip_plan: plan('per_title') })).toBe('1 of 4 titles rip');
	});

	it('counts every title the rip can write when the whole disc rips', () => {
		expect(groupCountText(titles, { rip_plan: plan('mkv_all') })).toBe('3 of 4 titles rip, 1 to transcode');
	});

	it('leaves out titles under the minimum, before and after Start', () => {
		const text = '2 of 4 titles rip, 1 to transcode';
		expect(groupCountText(titles, { rip_plan: plan('mkv_all', { min_length_seconds: 600 }) })).toBe(text);
		const started = { rip_invocation: 'mkv_all' as const, metadata_json: { rip_min_length_seconds: 600 } };
		expect(groupCountText(titles, started)).toBe(text);
	});

	it('counts every length when a started rip recorded no minimum', () => {
		expect(groupCountText(titles, { rip_invocation: 'mkv_all' })).toBe('3 of 4 titles rip, 1 to transcode');
		expect(groupCountText(titles, { rip_invocation: 'mkv_all', metadata_json: {} })).toBe(
			'3 of 4 titles rip, 1 to transcode'
		);
	});
});

describe('modeReason', () => {
	it.each([
		[plan('mkv_all', { ticked_percent: 72 }), false, 'Auto: 72% ticked, full disc from 50%'],
		[
			plan('per_title', { ticked_percent: 72, full_disc_percent: null }),
			false,
			'Auto: 72% ticked, full disc from 100%'
		],
		[plan('mkv_all', { ticked_percent: 72 }), true, 'Auto: 72% ticked, full disc from 50%, set for this disc'],
		[plan('mkv_all', { method: 'mkv_all' }), false, 'from the settings'],
		[plan('per_title', { method: 'per_title' }), true, 'set for this disc']
	])('%#', (ripPlan, overridden, text) => {
		expect(modeReason(ripPlan, overridden)).toBe(text);
	});

	it.each([
		['the settings say Full disc', plan('per_title', { method: 'mkv_all', forced_per_title: true }), false],
		['the operator picked Full disc', plan('per_title', { method: 'mkv_all', forced_per_title: true }), true],
		['Auto weighed enough for a full disc', plan('per_title', { ticked_percent: 84, forced_per_title: true }), false]
	])('says a title with no row ruled the full disc out when %s', (_, ripPlan, overridden) => {
		expect(modeReason(ripPlan, overridden)).toBe(
			'Full disc is not possible: MakeMKV lists a title that has no row here'
		);
	});
});
