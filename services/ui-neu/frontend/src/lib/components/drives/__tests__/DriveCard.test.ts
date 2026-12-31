import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor, within } from '$lib/testing/render';
import DriveCard from '../DriveCard.svelte';
import type { DriveView as Drive, SessionView, TranscodePresetView } from '$lib/types/api.gen';
import { setTranscoderEnabled } from '$lib/stores/config';
vi.mock('$lib/api/drives', () => ({
	updateDrive: vi.fn(() => Promise.resolve()),
	unenrollDrive: vi.fn(() => Promise.resolve()),
	cancelDriveScan: vi.fn(() => Promise.resolve())
}));
vi.mock('$lib/api/jobs', () => ({
	triggerManual: vi.fn(() => Promise.resolve({ drive_id: 'drv_1', session_id: null }))
}));
import { triggerManual } from '$lib/api/jobs';
const triggerManualMock = vi.mocked(triggerManual);
import { updateDrive, unenrollDrive, cancelDriveScan } from '$lib/api/drives';
const updateDriveMock = vi.mocked(updateDrive);
const unenrollDriveMock = vi.mocked(unenrollDrive);
const cancelDriveScanMock = vi.mocked(cancelDriveScan);

function createDrive(overrides: Partial<Drive> = {}): Drive {
	return {
		id: 'drv_1',
		hostname: 'arm-host',
		device_path: '/dev/sr0',
		display_name: 'Main Drive',
		status: 'online',
		last_seen_at: null,
		media_status: null,
		media_status_at: null,
		scanning: false,
		default_session_id: null,
		rip_speed: null,
		drive_mode: null,
		uhd_capable: false,
		rip_method: null,
		rip_end_on_completion_message: null,
		prescan_timeout: null,
		scan_idle_timeout_seconds: null,
		created_at: null,
		updated_at: null,
		lifecycle: 'enrolled',
		present: true,
		identity_kind: 'by_id',
		serial: 'SN123',
		by_id_name: 'usb-VENDOR_MODEL_SN123-0:0',
		vendor: 'VENDOR',
		model: 'MODEL',
		last_error: null,
		current_job: null,
		...overrides
	};
}

function renderDrive(overrides: Partial<Drive> = {}, sessions: SessionView[] = []) {
	return renderComponent(DriveCard, { props: { drive: createDrive(overrides), sessions } });
}

describe('DriveCard', () => {
	afterEach(() => {
		cleanup();
		vi.clearAllMocks();
	});

	describe('rendering', () => {
		it('renders drive name, device path, 4K toggle, and action bar', () => {
			renderDrive();
			expect(screen.getByText('Main Drive')).toBeInTheDocument();
			expect(screen.getByText('Idle')).toBeInTheDocument();
			const matches = screen.getAllByText('/dev/sr0');
			expect(matches.length).toBeGreaterThan(0);
			// Action bar buttons
			expect(screen.getByTestId('drive-start-rip')).toBeInTheDocument();
			expect(screen.getByTestId('drive-session-select')).toBeInTheDocument();
			expect(screen.queryByText('Remove')).not.toBeInTheDocument();
		});

		it('shows hostname when available', () => {
			renderDrive({ hostname: 'media-box' });
			expect(screen.getByText(/media-box/)).toBeInTheDocument();
		});

		it('shows the 4K toggle', () => {
			renderDrive();
			expect(screen.getByText('4K')).toBeInTheDocument();
		});

		it('shows media status badge when present', () => {
			renderDrive({ media_status: 'loaded' });
			expect(screen.getByText('loaded')).toBeInTheDocument();
		});

		it('falls back to device path when no display name', () => {
			renderDrive({ display_name: null });
			const matches = screen.getAllByText('/dev/sr0');
			expect(matches.find((el) => el.tagName === 'H3')).toBeDefined();
		});

		it('falls back to Drive id when no display name or device path', () => {
			renderDrive({ display_name: null, device_path: '' });
			expect(screen.getByText('Drive drv_1')).toBeInTheDocument();
		});

		it('marks the 4K chip with a caution dot in place of the faint info glyph', () => {
			const { container } = renderDrive();
			const uhd = container.querySelector('.drive-card-uhd')!;
			expect(uhd.querySelector('.status-mark')).toHaveAttribute('data-result', 'caution');
			expect(uhd.querySelector('svg[data-icon="info"]')).toBeNull();
		});

		it('renders the detached copy and dims the card when offline and absent', () => {
			const { container } = renderDrive({ status: 'offline', present: false, media_status: 'detached' });
			const pill = screen.getByText('detached: reconnect the drive');
			// the filled pill carries the state on its own; the design draws no icon in it
			expect(pill.querySelector('svg')).toBeNull();
			// the shell's only status-driven style is opacity-60 while
			// detached, carried here as the data-detached state hook.
			expect(container.querySelector('.drive-card')).toHaveAttribute('data-detached', 'true');
		});

		// The card shell is a fixed `border-primary/20` box: drive status colours the inline header label
		// only, never the card. So the shell stays a plain `card` - `card-status` would add a 4px
		// left accent stripe; assert the shell's classes here.
		it.each(['online', 'offline', 'error'] as const)(
			'keeps the card shell free of a status accent when status is %s',
			(status) => {
				const { container } = renderDrive({ status });
				const card = container.querySelector('.drive-card');
				expect(card).toHaveClass('card');
				expect(card).not.toHaveClass('card-status');
				expect(card).not.toHaveAttribute('data-status');
			}
		);

		it('shows the error reason', () => {
			renderDrive({ status: 'error', last_error: 'identity mismatch: row is bound to X' });
			expect(screen.getByText(/identity mismatch: row is bound to X/)).toBeInTheDocument();
		});

		it('shows an amber offline label when enrolled, offline, and still present', () => {
			renderDrive({ status: 'offline', present: true, media_status: null });
			const badge = screen.getByTestId('drive-status-label');
			expect(badge).toHaveTextContent('offline');
			expect(badge.className).toContain('badge-warning');
		});
	});

	describe('prescan overrides badge', () => {
		it('shows custom badge when prescan overrides are set', () => {
			renderDrive({ prescan_timeout: 600 });
			expect(screen.getByText('1 custom')).toBeInTheDocument();
		});

		it('hides custom badge when no prescan overrides', () => {
			renderDrive();
			expect(screen.queryByText(/custom/)).not.toBeInTheDocument();
		});
	});

	describe('prescan settings panel', () => {
		it('shows prescan inputs in settings panel', async () => {
			renderDrive();
			await fireEvent.click(screen.getByTitle('Drive settings'));
			expect(screen.getByRole('heading', { name: /Main Drive settings/i })).toBeInTheDocument();
			expect(screen.getByText('Scan time limit')).toBeInTheDocument();
			expect(screen.queryByText('Pre-scan Cache')).not.toBeInTheDocument();
			expect(screen.queryByText('Pre-scan Retries')).not.toBeInTheDocument();
			expect(screen.queryByText('Enum Timeout')).not.toBeInTheDocument();
		});

		it('shows the scan idle limit beside the scan time limit', async () => {
			renderDrive();
			await fireEvent.click(screen.getByTitle('Drive settings'));
			expect(screen.getByText('Scan idle limit')).toBeInTheDocument();
		});

		it('saves the scan idle limit on blur', async () => {
			const { updateDrive } = await import('$lib/api/drives');
			renderDrive();
			await fireEvent.click(screen.getByTitle('Drive settings'));
			const idleInput = screen.getByLabelText(/Scan idle limit/) as HTMLInputElement;
			await fireEvent.input(idleInput, { target: { value: '90' } });
			await fireEvent.blur(idleInput);
			expect(updateDrive).toHaveBeenCalledWith('drv_1', { scan_idle_timeout_seconds: 90 });
		});

		it('shows the tooltip for the scan timeout', async () => {
			renderDrive();
			await fireEvent.click(screen.getByTitle('Drive settings'));
			expect(screen.getByText(/host-wide disc read limit/)).toBeInTheDocument();
		});

		it('populates the scan timeout input from the drive', async () => {
			renderDrive({ prescan_timeout: 900 });
			await fireEvent.click(screen.getByTitle('Drive settings'));
			expect((screen.getByLabelText(/Scan time limit/) as HTMLInputElement).value).toBe('900');
		});

		it('saves the scan timeout on blur', async () => {
			const { updateDrive } = await import('$lib/api/drives');
			renderDrive();
			await fireEvent.click(screen.getByTitle('Drive settings'));
			const timeoutInput = screen.getByLabelText(/Scan time limit/) as HTMLInputElement;
			await fireEvent.input(timeoutInput, { target: { value: '900' } });
			await fireEvent.blur(timeoutInput);
			expect(updateDrive).toHaveBeenCalledWith('drv_1', { prescan_timeout: 900 });
		});

		it('saves rip speed without throwing on the number-bound input', async () => {
			renderDrive();
			await fireEvent.click(screen.getByTitle('Drive settings'));
			const speedInput = screen.getByLabelText(/Rip Speed/) as HTMLInputElement;
			// bind:value on a number input yields a number, not a string; saveSpeed
			// must coerce before trimming (regression: ".trim is not a function").
			await fireEvent.input(speedInput, { target: { value: '4' } });
			await fireEvent.blur(speedInput);
			expect(updateDriveMock).toHaveBeenCalledWith('drv_1', { rip_speed: 4 });
		});
	});

	describe('interactions', () => {
		it('enters and exits edit mode via Rename button', async () => {
			renderDrive();
			await fireEvent.click(screen.getByText('Rename'));
			expect(screen.getByDisplayValue('Main Drive')).toBeInTheDocument();
			expect(screen.getByText('Save')).toBeInTheDocument();
			await fireEvent.click(screen.getByText('Cancel'));
			expect(screen.getByText('Rename')).toBeInTheDocument();
		});
	});

	describe('cancel scan', () => {
		it('is offered, with an accessible name, while the ripper reports a scan', () => {
			renderDrive({ media_status: 'loaded', scanning: true });
			expect(screen.getByRole('button', { name: 'Cancel scan' })).toBe(screen.getByTestId('drive-cancel-scan'));
		});

		it('is absent while no scan is running', () => {
			renderDrive({ media_status: 'loaded', scanning: false });
			expect(screen.queryByTestId('drive-cancel-scan')).not.toBeInTheDocument();
		});

		it('is absent when there is no disc', () => {
			renderDrive({ media_status: 'no_disc', scanning: true });
			expect(screen.queryByTestId('drive-cancel-scan')).not.toBeInTheDocument();
		});

		it('is absent once the drive has a job', () => {
			renderDrive({
				media_status: 'loaded',
				scanning: true,
				current_job: { id: 'job_1', title: 'X', status: 'created' }
			});
			expect(screen.queryByTestId('drive-cancel-scan')).not.toBeInTheDocument();
		});

		it('cancels the scan and refreshes the drive list', async () => {
			const onupdate = vi.fn();
			renderComponent(DriveCard, {
				props: { drive: createDrive({ media_status: 'loaded', scanning: true }), sessions: [], onupdate }
			});
			await fireEvent.click(screen.getByTestId('drive-cancel-scan'));
			await waitFor(() => expect(onupdate).toHaveBeenCalled());
			expect(cancelDriveScanMock).toHaveBeenCalledWith('drv_1');
		});

		it('shows a failure inline', async () => {
			cancelDriveScanMock.mockRejectedValueOnce(new Error('the drive has a job'));
			renderDrive({ media_status: 'loaded', scanning: true });
			await fireEvent.click(screen.getByTestId('drive-cancel-scan'));
			await waitFor(() =>
				expect(screen.getByTestId('drive-cancel-scan-error')).toHaveTextContent('the drive has a job')
			);
		});
	});

	describe('unenroll', () => {
		it('Unenroll asks in the shared confirm dialog, then calls the API and notifies', async () => {
			const onupdate = vi.fn();
			renderComponent(DriveCard, { props: { drive: createDrive(), sessions: [], onupdate } });
			await fireEvent.click(screen.getByTestId('drive-unenroll'));
			const dialog = await screen.findByRole('dialog');
			expect(dialog).toHaveTextContent('Unenroll Main Drive?');
			expect(dialog).toHaveTextContent(
				'Its ripper container is stopped and removed. If the drive is still connected it reappears under Detected on the next scan.'
			);
			expect(unenrollDriveMock).not.toHaveBeenCalled();
			await fireEvent.click(within(dialog).getByRole('button', { name: 'Unenroll' }));
			await waitFor(() => expect(onupdate).toHaveBeenCalled());
			expect(unenrollDriveMock).toHaveBeenCalledWith('drv_1');
			expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
		});

		it('Cancel leaves the drive enrolled', async () => {
			renderDrive();
			await fireEvent.click(screen.getByTestId('drive-unenroll'));
			const dialog = await screen.findByRole('dialog');
			await fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
			expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
			expect(unenrollDriveMock).not.toHaveBeenCalled();
		});

		it('Unenroll is disabled while ripping', () => {
			renderDrive({ status: 'online', current_job: { id: 'job_1', title: 'X', status: 'ripping' } });
			expect(screen.getByTestId('drive-unenroll')).toBeDisabled();
		});

		it('Unenroll is disabled while a pre-rip job is live', () => {
			renderDrive({ status: 'online', current_job: { id: 'job_1', title: 'X', status: 'awaiting_review' } });
			expect(screen.getByTestId('drive-unenroll')).toBeDisabled();
		});

		it('never shows Remove', () => {
			renderDrive({ status: 'offline' });
			expect(screen.queryByText('Remove')).not.toBeInTheDocument();
		});

		it('surfaces an unenroll failure inline instead of swallowing it', async () => {
			unenrollDriveMock.mockRejectedValueOnce(new Error('cannot unenroll: a drive is ripping'));
			renderDrive();
			await fireEvent.click(screen.getByTestId('drive-unenroll'));
			await fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Unenroll' }));
			await waitFor(() =>
				expect(screen.getByTestId('drive-unenroll-error')).toHaveTextContent('cannot unenroll: a drive is ripping')
			);
			expect(screen.getByTestId('drive-unenroll')).not.toBeDisabled();
		});
	});

	describe('manual rip', () => {
		it('renders the session select with "— none —" and prop sessions (built-in flagged)', () => {
			renderDrive({}, [
				{ id: 'ses_1', name: 'Movies', is_builtin: false } as SessionView,
				{ id: 'ses_2', name: 'Stock', is_builtin: true } as SessionView
			]);
			const sel = screen.getByTestId('drive-session-select') as HTMLSelectElement;
			const opts = Array.from(sel.options).map((o) => o.textContent?.trim());
			expect(opts[0]).toBe('- none -');
			expect(opts).toContain('Movies');
			expect(opts).toContain('Stock (built-in)');
		});

		it('Start rip triggers manual with the drive id and null session by default', async () => {
			renderDrive({ id: 'drv_1' });
			await fireEvent.click(screen.getByTestId('drive-start-rip'));
			expect(triggerManualMock).toHaveBeenCalledWith({ drive_id: 'drv_1', session_id: null });
		});

		it('Start rip sends the chosen session id', async () => {
			renderDrive({ id: 'drv_1' }, [{ id: 'ses_1', name: 'Movies', is_builtin: false } as SessionView]);
			await fireEvent.change(screen.getByTestId('drive-session-select'), { target: { value: 'ses_1' } });
			await fireEvent.click(screen.getByTestId('drive-start-rip'));
			expect(triggerManualMock).toHaveBeenCalledWith({ drive_id: 'drv_1', session_id: 'ses_1' });
		});

		it.each([
			[
				'a rip in progress',
				{ status: 'ripping', current_job: { status: 'ripping' } },
				'The drive already has a job in progress'
			],
			['any live job', { current_job: { status: 'identifying' } }, 'The drive already has a job in progress'],
			['a detached drive', { status: 'offline', present: false, media_status: 'detached' }, 'not connected'],
			['an offline ripper', { status: 'offline', present: true }, "The drive's ripper is offline"],
			['no disc', { media_status: 'no_disc' }, 'No disc in the drive'],
			['an open tray', { media_status: 'tray_open' }, 'The tray is open'],
			['a drive spinning up', { media_status: 'not_ready' }, 'not ready yet'],
			['an unopenable drive', { media_status: 'unavailable' }, 'check its permissions']
		] as [string, Partial<Drive>, string][])('disables Start rip with a reason for %s', (_l, overrides, reason) => {
			renderDrive(overrides);
			const btn = screen.getByTestId('drive-start-rip');
			expect(btn).toBeDisabled();
			expect(btn.getAttribute('title')).toContain(reason);
		});

		it.each([null, 'loaded', 'unknown'] as const)('keeps Start rip enabled when media status is %s', (media) => {
			renderDrive({ media_status: media });
			const btn = screen.getByTestId('drive-start-rip');
			expect(btn).not.toBeDisabled();
			expect(btn).toHaveAttribute('title', 'Start a manual rip on this drive');
		});

		it('surfaces a trigger error inline', async () => {
			triggerManualMock.mockRejectedValueOnce(new Error('ripping is paused; no new jobs accepted'));
			renderDrive({ id: 'drv_1' });
			await fireEvent.click(screen.getByTestId('drive-start-rip'));
			await waitFor(() => expect(screen.getByTestId('drive-manual-error')).toHaveTextContent('ripping is paused'));
		});

		it('resets the session selection and calls onupdate after a successful rip', async () => {
			const onupdate = vi.fn();
			renderComponent(DriveCard, {
				props: {
					drive: createDrive({ id: 'drv_1' }),
					sessions: [{ id: 'ses_1', name: 'Movies', is_builtin: false } as SessionView],
					onupdate
				}
			});
			const sel = screen.getByTestId('drive-session-select') as HTMLSelectElement;
			await fireEvent.change(sel, { target: { value: 'ses_1' } });
			expect(sel.value).toBe('ses_1');
			await fireEvent.click(screen.getByTestId('drive-start-rip'));
			await waitFor(() => expect(onupdate).toHaveBeenCalledTimes(1));
			expect(sel.value).toBe('');
		});
	});

	describe('default session', () => {
		const sessions = [
			{ id: 'ses_1', name: 'Movies', is_builtin: false } as SessionView,
			{ id: 'ses_2', name: 'Stock', is_builtin: true } as SessionView
		];

		it('seeds the select from drive.default_session_id and lists "— none —" + sessions', async () => {
			renderDrive({ default_session_id: 'ses_1' }, sessions);
			await fireEvent.click(screen.getByTitle('Drive settings'));
			const sel = screen.getByTestId('drive-default-session') as HTMLSelectElement;
			expect(sel.value).toBe('ses_1');
			const opts = Array.from(sel.options).map((o) => o.textContent?.trim());
			expect(opts[0]).toBe('- none -');
			expect(opts).toContain('Movies');
			expect(opts).toContain('Stock (built-in)');
		});

		it('saves the chosen session on change', async () => {
			renderDrive({ id: 'drv_1', default_session_id: null }, sessions);
			await fireEvent.click(screen.getByTitle('Drive settings'));
			await fireEvent.change(screen.getByTestId('drive-default-session'), { target: { value: 'ses_2' } });
			await waitFor(() => expect(updateDriveMock).toHaveBeenCalledWith('drv_1', { default_session_id: 'ses_2' }));
		});

		it('clears the default (null) when "— none —" is chosen', async () => {
			renderDrive({ id: 'drv_1', default_session_id: 'ses_1' }, sessions);
			await fireEvent.click(screen.getByTitle('Drive settings'));
			await fireEvent.change(screen.getByTestId('drive-default-session'), { target: { value: '' } });
			await waitFor(() => expect(updateDriveMock).toHaveBeenCalledWith('drv_1', { default_session_id: null }));
		});

		it('surfaces a save error inline', async () => {
			updateDriveMock.mockRejectedValueOnce(new Error('default boom'));
			renderDrive({ id: 'drv_1', default_session_id: null }, sessions);
			await fireEvent.click(screen.getByTitle('Drive settings'));
			await fireEvent.change(screen.getByTestId('drive-default-session'), { target: { value: 'ses_1' } });
			await waitFor(() => expect(screen.getByTestId('drive-default-session-error')).toHaveTextContent('default boom'));
		});
	});

	describe('ripper-only deployment (not transcode-capable)', () => {
		const sessions = [
			{ id: 'ses_raw', name: 'Raw finalize', is_builtin: true, transcode_preset_id: null } as SessionView,
			{ id: 'ses_pass', name: 'Passthrough', is_builtin: false, transcode_preset_id: 'tpr_none' } as SessionView,
			{ id: 'ses_enc', name: 'Plex 1080p', is_builtin: false, transcode_preset_id: 'tpr_hb' } as SessionView
		];
		const transcodePresets = [
			{ id: 'tpr_none', tool: 'none' } as TranscodePresetView,
			{ id: 'tpr_hb', tool: 'handbrake' } as TranscodePresetView
		];

		function render(overrides: Partial<Drive> = {}) {
			return renderComponent(DriveCard, { props: { drive: createDrive(overrides), sessions, transcodePresets } });
		}

		function optionLabels(testId: string): string[] {
			const sel = screen.getByTestId(testId) as HTMLSelectElement;
			return Array.from(sel.options).map((o) => o.textContent?.trim() ?? '');
		}

		afterEach(() => setTranscoderEnabled(true));

		it('Start-rip picker offers only passthrough sessions', () => {
			setTranscoderEnabled(false);
			render();
			expect(optionLabels('drive-session-select')).toEqual(['- none -', 'Raw finalize (built-in)', 'Passthrough']);
		});

		it('default-session picker offers only passthrough sessions', async () => {
			setTranscoderEnabled(false);
			render();
			await fireEvent.click(screen.getByTitle('Drive settings'));
			expect(optionLabels('drive-default-session')).toEqual(['- none -', 'Raw finalize (built-in)', 'Passthrough']);
		});

		it('keeps an already-saved encode default visible so the select shows the real value', async () => {
			setTranscoderEnabled(false);
			render({ default_session_id: 'ses_enc' });
			await fireEvent.click(screen.getByTitle('Drive settings'));
			const sel = screen.getByTestId('drive-default-session') as HTMLSelectElement;
			expect(sel.value).toBe('ses_enc');
			expect(optionLabels('drive-default-session')).toContain('Plex 1080p');
			// ...but it is still not offered for a new manual rip.
			expect(optionLabels('drive-session-select')).not.toContain('Plex 1080p');
		});

		it('capable deployment keeps every session in both pickers', async () => {
			setTranscoderEnabled(true);
			render();
			expect(optionLabels('drive-session-select')).toContain('Plex 1080p');
			await fireEvent.click(screen.getByTitle('Drive settings'));
			expect(optionLabels('drive-default-session')).toContain('Plex 1080p');
		});
	});

	describe('skeleton', () => {
		it('renders a SkeletonCard when drive prop is omitted', () => {
			const { container } = renderComponent(DriveCard, { props: {} });
			expect(container.querySelector('[aria-busy="true"]')).not.toBeNull();
		});
	});

	describe('rip mode', () => {
		it('offers Default (follow the global switch), Auto and Manual; Default writes null', async () => {
			renderComponent(DriveCard, { props: { drive: createDrive({ drive_mode: 'manual' }), globalAutoRip: true } });
			const select = screen.getByLabelText(/rip mode/i) as HTMLSelectElement;
			expect(select.value).toBe('manual');
			expect(screen.getByRole('option', { name: 'Default (Auto)' })).toBeInTheDocument();
			await fireEvent.change(select, { target: { value: '' } });
			await waitFor(() => expect(updateDriveMock).toHaveBeenCalledWith('drv_1', { drive_mode: null }));
		});

		it('names the global default it would follow', () => {
			renderComponent(DriveCard, { props: { drive: createDrive(), globalAutoRip: false } });
			expect(screen.getByRole('option', { name: 'Default (Manual)' })).toBeInTheDocument();
			expect((screen.getByLabelText(/rip mode/i) as HTMLSelectElement).value).toBe('');
		});
	});

	describe('essentials variant (setup walkthrough)', () => {
		it('shows Ready for an online drive and saves the name on blur and 4K on change', async () => {
			renderComponent(DriveCard, {
				props: {
					drive: createDrive({ display_name: null, connection: 'usb' } as Partial<Drive>),
					variant: 'essentials'
				}
			});
			expect(screen.getByText('Ready')).toBeInTheDocument();
			expect(screen.getByText('VENDOR MODEL')).toBeInTheDocument();
			expect(screen.getByText('USB')).toBeInTheDocument();
			expect(screen.queryByLabelText(/rip mode/i)).toBeNull();
			const name = screen.getByLabelText(/^friendly name/i);
			await fireEvent.input(name, { target: { value: 'Living room' } });
			await fireEvent.blur(name);
			await waitFor(() => expect(updateDriveMock).toHaveBeenCalledWith('drv_1', { display_name: 'Living room' }));
			await fireEvent.click(screen.getByLabelText(/^this drive can read 4k uhd/i));
			await waitFor(() => expect(updateDriveMock).toHaveBeenCalledWith('drv_1', { uhd_capable: true }));
		});

		it('shows Starting ripper until the drive comes online, and a reported error', () => {
			const { unmount } = renderComponent(DriveCard, {
				props: { drive: createDrive({ status: 'offline' }), variant: 'essentials' }
			});
			expect(screen.getByText('Starting ripper...')).toBeInTheDocument();
			unmount();
			renderComponent(DriveCard, {
				props: { drive: createDrive({ last_error: 'container exited 125' }), variant: 'essentials' }
			});
			expect(screen.getByText('container exited 125')).toBeInTheDocument();
		});

		it('says a detached drive is not connected instead of starting', () => {
			renderComponent(DriveCard, {
				props: {
					drive: createDrive({ status: 'offline', present: false, media_status: 'detached' }),
					variant: 'essentials'
				}
			});
			expect(screen.getByText('Not connected')).toBeInTheDocument();
			expect(screen.queryByText('Starting ripper...')).toBeNull();
		});

		it('shows why it ejected an already-ripped disc instead of Ready', () => {
			renderComponent(DriveCard, {
				props: {
					drive: createDrive({ notice: 'Ejected a disc already ripped as Heat on 2026-10-12.' }),
					variant: 'essentials'
				}
			});
			expect(screen.getByText('Disc ejected')).toBeInTheDocument();
			expect(screen.getByText('Ejected a disc already ripped as Heat on 2026-10-12.')).toBeInTheDocument();
			expect(screen.queryByText('Ready')).toBeNull();
		});

		it('does not save an unchanged name', async () => {
			renderComponent(DriveCard, { props: { drive: createDrive(), variant: 'essentials' } });
			const name = screen.getByLabelText(/^friendly name/i);
			await fireEvent.input(name, { target: { value: 'Main Drive' } });
			await fireEvent.blur(name);
			expect(updateDriveMock).not.toHaveBeenCalled();
		});
	});
});
