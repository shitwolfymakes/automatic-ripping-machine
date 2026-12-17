// The drive card's settings slide-over, rendered directly. The drives API is
// mocked the same way as in DriveCard.branches.test.ts; the slide-over renders
// for real.
//
// Open arms the coverage tool reports for the Rip method and End each title
// fields that are Svelte's, not the panel's, and cannot run: the `?? ''` on
// `{drive.id}` in each field's id and label `for` (a drive id is a string), the
// `?? ''` on each select's value (ripMethodChoice and overrideChoice always
// return a string), the `?? ''` on the default option's label (the global
// method is always a key of RIP_METHOD_LABELS), and in each method option the
// value effect's unchanged arm and its `?? ''` (the effect runs once: the
// methods are a constant list of strings).
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor } from '$lib/testing/render';
import DriveSettingsPanel from '../DriveSettingsPanel.svelte';
import type { DriveView as Drive, SessionView } from '$lib/types/api.gen';
import { createDrive } from '../../../__fixtures__/drive';

vi.mock('$lib/api/drives', () => ({
	updateDrive: vi.fn(() => Promise.resolve())
}));
import { updateDrive } from '$lib/api/drives';
const updateDriveMock = vi.mocked(updateDrive);

type Defaults = NonNullable<Parameters<typeof renderComponent>[1]>;

const SESSIONS = [
	{ id: 'ses_1', name: 'Movies', is_builtin: false },
	{ id: 'ses_2', name: 'Stock', is_builtin: true }
] as SessionView[];

const FIELDS = [
	{
		label: /Scan time limit/,
		key: 'prescan_timeout',
		min: 30,
		max: 3600,
		unit: '(s)',
		tooltip:
			'The longest a scan may run in total, even while MakeMKV keeps printing output. The host-wide disc read limit (25 minutes unless changed) stops it sooner when that is shorter'
	},
	{
		label: /Scan idle limit/,
		key: 'scan_idle_timeout_seconds',
		min: 30,
		max: 3600,
		unit: '(s)',
		tooltip: 'How long MakeMKV may print nothing before the scan is abandoned. It cannot exceed the scan time limit'
	}
] as const;

function renderPanel(overrides: Partial<Drive> = {}, props: Record<string, unknown> = {}) {
	return renderComponent(DriveSettingsPanel, {
		props: { drive: createDrive(overrides), open: true, sessions: SESSIONS, ...props }
	} as Defaults);
}

// The card mounts the panel closed and opens it later, which is when the
// inputs hold the drive's values (they sync while the panel is closed).
async function renderSyncedPanel(overrides: Partial<Drive> = {}, props: Record<string, unknown> = {}) {
	const result = renderPanel(overrides, { ...props, open: false });
	await result.rerender({ open: true });
	return result;
}

function input(label: RegExp): HTMLInputElement {
	return screen.getByLabelText(label) as HTMLInputElement;
}

function sessionSelect(): HTMLSelectElement {
	return screen.getByTestId('drive-default-session') as HTMLSelectElement;
}

async function typeInto(el: HTMLInputElement, value: string) {
	await fireEvent.input(el, { target: { value } });
}

async function typeAndBlur(el: HTMLInputElement, value: string) {
	await typeInto(el, value);
	await fireEvent.blur(el);
}

async function expectPanelClosed() {
	await waitFor(() => expect(screen.queryByTestId('drive-default-session')).toBeNull());
}

function deferredUpdate() {
	let resolve: () => void = () => {};
	updateDriveMock.mockReturnValueOnce(
		new Promise<void>((r) => {
			resolve = r;
		}) as never
	);
	return () => resolve();
}

beforeEach(() => {
	updateDriveMock.mockReset();
	updateDriveMock.mockResolvedValue(undefined as never);
});

afterEach(() => {
	cleanup();
});

describe('DriveSettingsPanel panel', () => {
	it('titles the panel with the display name', () => {
		renderPanel({ display_name: 'Living Room' });
		expect(screen.getByText('Living Room settings')).toBeTruthy();
	});

	it('titles the panel with the device path when there is no display name', () => {
		renderPanel({ display_name: null, device_path: '/dev/sr7' });
		expect(screen.getByText('/dev/sr7 settings')).toBeTruthy();
	});

	it('titles the panel Drive when there is no display name or device path', () => {
		renderPanel({ display_name: null, device_path: '' });
		expect(screen.getByText('Drive settings')).toBeTruthy();
	});

	it('renders nothing while closed', () => {
		renderPanel({}, { open: false });
		expect(screen.queryByTestId('drive-default-session')).toBeNull();
		expect(screen.queryByText('Main Drive settings')).toBeNull();
	});
});

describe('DriveSettingsPanel default session', () => {
	it('shows the drive default and lists the sessions with a built-in suffix', () => {
		renderPanel({ default_session_id: 'ses_2' });
		expect(sessionSelect().value).toBe('ses_2');
		expect(Array.from(sessionSelect().options).map((o) => o.textContent)).toEqual([
			'- none -',
			'Movies',
			'Stock (built-in)'
		]);
	});

	it('keeps the default and shows new names when the sessions re-render with the same ids', async () => {
		const { rerender } = renderPanel({ default_session_id: 'ses_2' });
		await rerender({ sessions: SESSIONS.map((s, i) => ({ ...s, name: i === 0 ? 'Films' : s.name })) });
		expect(Array.from(sessionSelect().options).map((o) => o.textContent)).toEqual([
			'- none -',
			'Films',
			'Stock (built-in)'
		]);
		expect(sessionSelect().value).toBe('ses_2');
	});

	it('shows none when the drive has no default session', () => {
		renderPanel();
		expect(sessionSelect().value).toBe('');
	});

	it('saves the chosen session id', async () => {
		const onupdate = vi.fn();
		renderPanel({}, { onupdate });
		await fireEvent.change(sessionSelect(), { target: { value: 'ses_1' } });
		await waitFor(() => expect(onupdate).toHaveBeenCalledTimes(1));
		expect(updateDriveMock).toHaveBeenCalledWith('drv_1', { default_session_id: 'ses_1' });
	});

	it('sends null when none is chosen', async () => {
		renderPanel({ default_session_id: 'ses_1' });
		await fireEvent.change(sessionSelect(), { target: { value: '' } });
		await waitFor(() => expect(updateDriveMock).toHaveBeenCalledWith('drv_1', { default_session_id: null }));
	});

	it('shows the error message when the save fails with an Error', async () => {
		updateDriveMock.mockRejectedValueOnce(new Error('Session is gone'));
		renderPanel();
		await fireEvent.change(sessionSelect(), { target: { value: 'ses_1' } });
		expect((await screen.findByTestId('drive-default-session-error')).textContent).toBe('Session is gone');
	});

	it('shows a fallback message when the save fails with a non-Error', async () => {
		updateDriveMock.mockRejectedValueOnce('nope');
		renderPanel();
		await fireEvent.change(sessionSelect(), { target: { value: 'ses_1' } });
		expect((await screen.findByTestId('drive-default-session-error')).textContent).toBe(
			'Failed to set default session'
		);
	});

	it('clears an earlier error when the next save starts', async () => {
		updateDriveMock.mockRejectedValueOnce(new Error('boom'));
		renderPanel();
		await fireEvent.change(sessionSelect(), { target: { value: 'ses_1' } });
		await screen.findByTestId('drive-default-session-error');
		await fireEvent.change(sessionSelect(), { target: { value: 'ses_2' } });
		await waitFor(() => expect(screen.queryByTestId('drive-default-session-error')).toBeNull());
	});

	it('disables the select while the save is in flight', async () => {
		const finish = deferredUpdate();
		renderPanel();
		await fireEvent.change(sessionSelect(), { target: { value: 'ses_1' } });
		await waitFor(() => expect(sessionSelect().disabled).toBe(true));
		finish();
		await waitFor(() => expect(sessionSelect().disabled).toBe(false));
	});
});

describe('DriveSettingsPanel rip speed', () => {
	const speed = () => input(/Rip Speed/);

	it('shows the drive rip speed', async () => {
		await renderSyncedPanel({ rip_speed: 4 });
		expect(speed().value).toBe('4');
	});

	it('is blank when the drive has no rip speed', () => {
		renderPanel();
		expect(speed().value).toBe('');
	});

	it('saves a changed speed on blur', async () => {
		const onupdate = vi.fn();
		renderPanel({ rip_speed: 4 }, { onupdate });
		await typeAndBlur(speed(), '8');
		await waitFor(() => expect(onupdate).toHaveBeenCalledTimes(1));
		expect(updateDriveMock).toHaveBeenCalledWith('drv_1', { rip_speed: 8 });
	});

	it('sends null when the speed is cleared', async () => {
		renderPanel({ rip_speed: 4 });
		await typeAndBlur(speed(), '');
		await waitFor(() => expect(updateDriveMock).toHaveBeenCalledWith('drv_1', { rip_speed: null }));
	});

	it('sends nothing when the speed is unchanged', async () => {
		await renderSyncedPanel({ rip_speed: 4 });
		await fireEvent.blur(speed());
		expect(updateDriveMock).not.toHaveBeenCalled();
	});

	it('sends nothing when the speed is out of range', async () => {
		renderPanel({ rip_speed: 4 });
		await typeAndBlur(speed(), '100');
		expect(updateDriveMock).not.toHaveBeenCalled();
	});

	it('reverts the input when the save fails', async () => {
		updateDriveMock.mockRejectedValueOnce(new Error('boom'));
		renderPanel({ rip_speed: 4 });
		await typeAndBlur(speed(), '8');
		await waitFor(() => expect(speed().value).toBe('4'));
	});

	it('blurs the input on Enter', async () => {
		renderPanel({ rip_speed: 4 });
		speed().focus();
		await typeInto(speed(), '8');
		await fireEvent.keyDown(speed(), { key: 'Enter' });
		expect(document.activeElement).not.toBe(speed());
		await waitFor(() => expect(updateDriveMock).toHaveBeenCalledWith('drv_1', { rip_speed: 8 }));
	});

	it('ignores other keys', async () => {
		renderPanel({ rip_speed: 4 });
		await typeInto(speed(), '8');
		await fireEvent.keyDown(speed(), { key: 'a' });
		expect(speed().value).toBe('8');
		expect(screen.getByTestId('drive-default-session')).toBeTruthy();
	});

	it('reverts and closes the panel on Escape', async () => {
		renderPanel({ rip_speed: 4 });
		await typeInto(speed(), '8');
		await fireEvent.keyDown(speed(), { key: 'Escape' });
		await expectPanelClosed();
		expect(updateDriveMock).not.toHaveBeenCalled();
	});

	it('disables the input while saving', async () => {
		const finish = deferredUpdate();
		renderPanel({ rip_speed: 4 });
		await typeAndBlur(speed(), '8');
		await waitFor(() => expect(speed().disabled).toBe(true));
		finish();
		await waitFor(() => expect(speed().disabled).toBe(false));
	});
});

describe('DriveSettingsPanel prescan fields', () => {
	it('shows each label, unit and tooltip', () => {
		renderPanel();
		for (const f of FIELDS) {
			const row = input(f.label).closest('.field')!.querySelector('.field-label-row')!;
			const unit = row.querySelector('.drive-card-unit');
			if (f.unit) expect(unit?.textContent).toBe(f.unit);
			else expect(unit).toBeNull();
			expect(screen.getByText(f.tooltip)).toBeTruthy();
		}
	});

	it('limits each input to its range', () => {
		renderPanel();
		for (const f of FIELDS) {
			expect(input(f.label).min).toBe(String(f.min));
			expect(input(f.label).max).toBe(String(f.max));
		}
	});

	it('uses the global defaults as placeholders', () => {
		renderPanel({}, { globalDefaults: { prescan_timeout: 600, scan_idle_timeout_seconds: 180 } });
		expect(FIELDS.map((f) => input(f.label).placeholder)).toEqual(['600', '180']);
	});

	it('has blank placeholders when no global defaults are set', () => {
		renderPanel();
		expect(FIELDS.map((f) => input(f.label).placeholder)).toEqual(['', '']);
	});

	it('fills each input from the drive', async () => {
		await renderSyncedPanel({ prescan_timeout: 600, scan_idle_timeout_seconds: 90 });
		expect(FIELDS.map((f) => input(f.label).value)).toEqual(['600', '90']);
	});

	describe.each(FIELDS)('$key', (f) => {
		const inRange = f.min + 1;
		const field = () => input(f.label);

		it('saves a changed value on blur', async () => {
			const onupdate = vi.fn();
			renderPanel({}, { onupdate });
			await typeAndBlur(field(), String(inRange));
			await waitFor(() => expect(onupdate).toHaveBeenCalledTimes(1));
			expect(updateDriveMock).toHaveBeenCalledWith('drv_1', { [f.key]: inRange });
		});

		it('sends null when the value is cleared', async () => {
			renderPanel({ [f.key]: inRange });
			await typeAndBlur(field(), '');
			await waitFor(() => expect(updateDriveMock).toHaveBeenCalledWith('drv_1', { [f.key]: null }));
		});

		it('sends null and clears the input when the value equals the global default', async () => {
			renderPanel({ [f.key]: inRange }, { globalDefaults: { [f.key]: f.max } });
			await typeAndBlur(field(), String(f.max));
			await waitFor(() => expect(updateDriveMock).toHaveBeenCalledWith('drv_1', { [f.key]: null }));
			expect(field().value).toBe('');
		});

		it('sends nothing when the value is unchanged', async () => {
			await renderSyncedPanel({ [f.key]: inRange });
			await fireEvent.blur(field());
			expect(updateDriveMock).not.toHaveBeenCalled();
		});

		it('sends nothing when the value is out of range', async () => {
			renderPanel();
			await typeAndBlur(field(), String(f.max + 1));
			expect(updateDriveMock).not.toHaveBeenCalled();
		});

		it('reverts the input when the save fails', async () => {
			updateDriveMock.mockRejectedValueOnce(new Error('boom'));
			renderPanel({ [f.key]: inRange });
			await typeAndBlur(field(), String(f.max));
			await waitFor(() => expect(field().value).toBe(String(inRange)));
		});

		it('blurs the input on Enter', async () => {
			renderPanel();
			field().focus();
			await typeInto(field(), String(inRange));
			await fireEvent.keyDown(field(), { key: 'Enter' });
			expect(document.activeElement).not.toBe(field());
			await waitFor(() => expect(updateDriveMock).toHaveBeenCalledWith('drv_1', { [f.key]: inRange }));
		});

		it('ignores other keys', async () => {
			renderPanel();
			await typeInto(field(), String(inRange));
			await fireEvent.keyDown(field(), { key: 'a' });
			expect(field().value).toBe(String(inRange));
			expect(screen.getByTestId('drive-default-session')).toBeTruthy();
		});

		it('reverts and closes the panel on Escape', async () => {
			renderPanel();
			await typeInto(field(), String(inRange));
			await fireEvent.keyDown(field(), { key: 'Escape' });
			await expectPanelClosed();
			expect(updateDriveMock).not.toHaveBeenCalled();
		});

		it('disables the inputs while saving', async () => {
			const finish = deferredUpdate();
			renderPanel();
			await typeAndBlur(field(), String(inRange));
			await waitFor(() => expect(field().disabled).toBe(true));
			finish();
			await waitFor(() => expect(field().disabled).toBe(false));
		});
	});
});

describe('DriveSettingsPanel sync', () => {
	it('follows a drive update while closed', async () => {
		const { rerender } = renderPanel({ rip_speed: 4, prescan_timeout: 600 }, { open: false });
		await rerender({ drive: createDrive({ rip_speed: 8, prescan_timeout: 900 }) });
		await rerender({ open: true });
		expect(input(/Rip Speed/).value).toBe('8');
		expect(input(/Scan time limit/).value).toBe('900');
	});

	it('keeps typed text when the drive updates while open', async () => {
		const { rerender } = renderPanel({ rip_speed: 4, prescan_timeout: 600 });
		await typeInto(input(/Rip Speed/), '9');
		await typeInto(input(/Scan time limit/), '777');
		await rerender({ drive: createDrive({ rip_speed: 8, prescan_timeout: 900 }) });
		expect(input(/Rip Speed/).value).toBe('9');
		expect(input(/Scan time limit/).value).toBe('777');
	});
});

describe('DriveSettingsPanel onupdate', () => {
	it('is called after each kind of save', async () => {
		const onupdate = vi.fn();
		renderPanel({}, { onupdate });
		await fireEvent.change(sessionSelect(), { target: { value: 'ses_1' } });
		await waitFor(() => expect(onupdate).toHaveBeenCalledTimes(1));
		await typeAndBlur(input(/Rip Speed/), '8');
		await waitFor(() => expect(onupdate).toHaveBeenCalledTimes(2));
		await typeAndBlur(input(/Scan time limit/), '120');
		await waitFor(() => expect(onupdate).toHaveBeenCalledTimes(3));
	});

	it('is optional', async () => {
		renderPanel();
		await fireEvent.change(sessionSelect(), { target: { value: 'ses_1' } });
		await typeAndBlur(input(/Rip Speed/), '8');
		await typeAndBlur(input(/Scan time limit/), '120');
		await waitFor(() => expect(updateDriveMock).toHaveBeenCalledTimes(3));
	});
});

describe('DriveSettingsPanel docs links', () => {
	it('links the default session to the ARM help, and rip speed and pre-scan tuning to nothing', () => {
		renderPanel();
		expect(screen.getByRole('link', { name: 'Docs for Default session (opens in a new tab)' })).toHaveAttribute(
			'href',
			'/help/guide/configuring-arm#rip-presets-transcode-presets-and-sessions'
		);
		expect(screen.queryByRole('link', { name: 'Docs for Rip Speed (opens in a new tab)' })).toBeNull();
		for (const f of FIELDS)
			expect(screen.queryByRole('link', { name: `Docs for ${f.label} (opens in a new tab)` })).toBeNull();
	});
});

describe('DriveSettingsPanel end on completion message', () => {
	function endSelect(): HTMLSelectElement {
		return screen.getByTestId('drive-end-on-completion') as HTMLSelectElement;
	}

	it('labels the field and offers the default, named after the global value, then On and Off', () => {
		renderPanel({}, { globalRip: { rip_method: 'auto', rip_end_on_completion_message: true } });
		expect(screen.getByLabelText("End each title on MakeMKV's completion message")).toBe(endSelect());
		expect(Array.from(endSelect().options).map((o) => o.textContent)).toEqual(['Default (On)', 'On', 'Off']);
		expect(endSelect().value).toBe('');
	});

	it('names an Off global as Default (Off) when the panel is given no global of its own', () => {
		renderPanel();
		expect(endSelect().options[0].textContent).toBe('Default (Off)');
	});

	it('shows the drive override', () => {
		renderPanel({ rip_end_on_completion_message: false });
		expect(endSelect().value).toBe('off');
	});

	it.each([
		['on', true],
		['off', false],
		['', null]
	])('saves %j as %j', async (choice, expected) => {
		const onupdate = vi.fn();
		renderPanel({ rip_end_on_completion_message: choice === '' ? true : null }, { onupdate });
		await fireEvent.change(endSelect(), { target: { value: choice } });
		await waitFor(() => expect(onupdate).toHaveBeenCalledTimes(1));
		expect(updateDriveMock).toHaveBeenCalledWith('drv_1', { rip_end_on_completion_message: expected });
	});

	it('shows the error and does not refresh when the save fails, then clears it on the next save', async () => {
		const onupdate = vi.fn();
		updateDriveMock.mockRejectedValueOnce(new Error('nope'));
		renderPanel({}, { onupdate });
		await fireEvent.change(endSelect(), { target: { value: 'on' } });
		expect((await screen.findByTestId('drive-end-on-completion-error')).textContent).toBe('nope');
		expect(onupdate).not.toHaveBeenCalled();
		await fireEvent.change(endSelect(), { target: { value: 'off' } });
		await waitFor(() => expect(screen.queryByTestId('drive-end-on-completion-error')).toBeNull());
	});

	it('disables the select while the save is in flight', async () => {
		const finish = deferredUpdate();
		renderPanel();
		await fireEvent.change(endSelect(), { target: { value: 'on' } });
		await waitFor(() => expect(endSelect().disabled).toBe(true));
		finish();
		await waitFor(() => expect(endSelect().disabled).toBe(false));
	});
});

describe('DriveSettingsPanel rip method', () => {
	function methodSelect(): HTMLSelectElement {
		return screen.getByTestId('drive-rip-method') as HTMLSelectElement;
	}

	it('labels the field and offers the default, named after the global method, then the three methods', () => {
		renderPanel({}, { globalRip: { rip_method: 'per_title', rip_end_on_completion_message: false } });
		expect(screen.getByLabelText('Rip method')).toBe(methodSelect());
		expect(Array.from(methodSelect().options).map((o) => o.textContent)).toEqual([
			'Default (Always per title)',
			'Auto',
			'Always full disc',
			'Always per title'
		]);
		expect(methodSelect().value).toBe('');
	});

	it.each([
		['mkv_all', 'Default (Auto)'],
		['per_title', 'Default (Always per title)']
	] as const)('names the default of a disc image or folder drive under a global %s', (rip_method, label) => {
		renderPanel({ kind: 'virtual' }, { globalRip: { rip_method, rip_end_on_completion_message: false } });
		expect(methodSelect().options[0].textContent).toBe(label);
	});

	it('names Always full disc as the default when the panel is given no global of its own', () => {
		renderPanel();
		expect(methodSelect().options[0].textContent).toBe('Default (Always full disc)');
	});

	it('shows the drive override', () => {
		renderPanel({ rip_method: 'mkv_all' });
		expect(methodSelect().value).toBe('mkv_all');
	});

	it.each([
		['auto', 'auto'],
		['mkv_all', 'mkv_all'],
		['per_title', 'per_title'],
		['', null]
	])('saves %j as %j', async (choice, expected) => {
		const onupdate = vi.fn();
		renderPanel({ rip_method: choice === '' ? 'auto' : null }, { onupdate });
		await fireEvent.change(methodSelect(), { target: { value: choice } });
		await waitFor(() => expect(onupdate).toHaveBeenCalledTimes(1));
		expect(updateDriveMock).toHaveBeenCalledWith('drv_1', { rip_method: expected });
	});

	it('shows the error and does not refresh when the save fails, then clears it on the next save', async () => {
		const onupdate = vi.fn();
		updateDriveMock.mockRejectedValueOnce(new Error('nope'));
		renderPanel({}, { onupdate });
		await fireEvent.change(methodSelect(), { target: { value: 'auto' } });
		expect((await screen.findByTestId('drive-rip-method-error')).textContent).toBe('nope');
		expect(onupdate).not.toHaveBeenCalled();
		await fireEvent.change(methodSelect(), { target: { value: 'mkv_all' } });
		await waitFor(() => expect(screen.queryByTestId('drive-rip-method-error')).toBeNull());
	});

	it('disables the select while the save is in flight', async () => {
		const finish = deferredUpdate();
		renderPanel();
		await fireEvent.change(methodSelect(), { target: { value: 'auto' } });
		await waitFor(() => expect(methodSelect().disabled).toBe(true));
		finish();
		await waitFor(() => expect(methodSelect().disabled).toBe(false));
	});
});
