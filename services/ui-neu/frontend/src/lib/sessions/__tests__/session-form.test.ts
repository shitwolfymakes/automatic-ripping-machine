import { describe, it, expect } from 'vitest';
import {
	SESSION_FIELD_ORDER,
	parseOverrides,
	sessionErrors,
	sessionUpdate,
	sessionCreate,
	type SessionForm
} from '../session-form';

const form: SessionForm = {
	name: 'Movies',
	mediaType: 'movie',
	ripId: 'rip-1',
	tcId: 'tc-1',
	template: '{title}',
	extras: null,
	oneVersion: true,
	overrides: { a: 1 },
	removeRaw: false
};

describe('parseOverrides', () => {
	it('gives null for an empty field', () => {
		expect(parseOverrides('')).toBeNull();
	});

	it('gives null for a field of only spaces', () => {
		expect(parseOverrides('  \n\t ')).toBeNull();
	});

	it('gives the parsed object for JSON with spaces around it', () => {
		expect(parseOverrides('  {"a": 1}  ')).toEqual({ a: 1 });
	});

	it('throws a SyntaxError for text that is not JSON', () => {
		expect(() => parseOverrides('{nope')).toThrow(SyntaxError);
	});
});

describe('sessionUpdate', () => {
	it('carries the extras map of a movie session', () => {
		const extras = { trailer: '{title}/Trailers/{extra_title}' };
		expect(sessionUpdate({ ...form, extras })).toMatchObject({ extras_templates: extras });
		expect(sessionCreate({ ...form, extras })).toMatchObject({ media_type: 'movie', extras_templates: extras });
	});

	it('leaves extras_templates out when there is no map', () => {
		expect(sessionUpdate(form)).not.toHaveProperty('extras_templates');
	});

	it('gives the six fields and no media_type', () => {
		expect(sessionUpdate(form)).toEqual({
			name: 'Movies',
			rip_preset_id: 'rip-1',
			transcode_preset_id: 'tc-1',
			output_path_template: '{title}',
			tick_one_version: true,
			overrides_json: { a: 1 },
			remove_raw_on_complete: false
		});
	});

	it('sends a null transcode preset for a blank tcId', () => {
		expect(sessionUpdate({ ...form, tcId: '' }).transcode_preset_id).toBeNull();
	});
});

describe('sessionCreate', () => {
	it('gives the six fields plus media_type', () => {
		expect(sessionCreate(form)).toEqual({
			name: 'Movies',
			media_type: 'movie',
			rip_preset_id: 'rip-1',
			transcode_preset_id: 'tc-1',
			output_path_template: '{title}',
			tick_one_version: true,
			overrides_json: { a: 1 },
			remove_raw_on_complete: false
		});
	});
});

describe('sessionErrors', () => {
	it('flags each empty required field by its input id', () => {
		expect(sessionErrors({ name: '', ripId: '', template: '', overridesText: '{nope' })).toEqual({
			'sb-name': 'Name is required',
			'sb-rip': 'Choose a rip preset',
			'sb-path': 'Output path is required',
			'sb-overrides': 'Invalid JSON in overrides field'
		});
	});

	it('has no errors once name, rip preset and template are set and the overrides are blank or JSON', () => {
		const filled = { name: 'Movies', ripId: 'rip-1', template: 't' };
		expect(sessionErrors({ ...filled, overridesText: '' })).toEqual({});
		expect(sessionErrors({ ...filled, overridesText: '{"a": 1}' })).toEqual({});
	});

	it('lists the checked inputs in form order', () => {
		expect(SESSION_FIELD_ORDER).toEqual(['sb-name', 'sb-rip', 'sb-path', 'sb-overrides']);
	});
});
