import { afterEach, describe, expect, it, vi } from 'vitest';
import { downloadJson } from '../download-json';

afterEach(() => vi.restoreAllMocks());

describe('downloadJson', () => {
	it('offers the data as an indented JSON file and releases it', async () => {
		const create = vi.fn((_: Blob) => 'blob:x');
		const revoke = vi.fn();
		vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke }));
		const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
		downloadJson('a.json', { a: 1 });
		const link = click.mock.contexts[0] as HTMLAnchorElement | undefined;
		expect(link?.download).toBe('a.json');
		expect(link?.href).toBe('blob:x');
		expect(await create.mock.calls[0][0].text()).toBe('{\n  "a": 1\n}\n');
		expect(revoke).toHaveBeenCalledWith('blob:x');
	});
});
