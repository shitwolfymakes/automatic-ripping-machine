// The full drive card's actions: manual rip, cancel scan, unenroll, 4K and rip mode, with
// each one's busy flag, the unenroll confirmation and the three error messages.
import type { DriveView } from '$lib/types/api.gen';
import { cancelDriveScan, unenrollDrive, updateDrive } from '$lib/api/drives';
import { triggerManual } from '$lib/api/jobs';
import { errorMessage } from '$lib/utils/errors';

type BusyFlag = 'triggering' | 'cancellingScan' | 'unenrolling' | 'togglingUhd' | 'togglingMode';
type ErrorSlot = 'manualError' | 'cancelScanError' | 'unenrollError';

export class DriveCardActions {
	selectedSessionId = $state('');
	triggering = $state(false);
	manualError = $state<string | null>(null);
	unenrolling = $state(false);
	unenrollError = $state<string | null>(null);
	confirmUnenrollOpen = $state(false);
	cancellingScan = $state(false);
	cancelScanError = $state<string | null>(null);
	togglingUhd = $state(false);
	togglingMode = $state(false);

	/** Reloads the drive list; unenroll waits for it. */
	readonly #refresh: () => void | Promise<void>;

	constructor(refresh: () => void | Promise<void>) {
		this.#refresh = refresh;
	}

	/** Runs one action under its busy flag: a second call while busy is ignored, the action's error slot (when
	 * it has one) is cleared first and then holds the failure's message. */
	async #run(busy: BusyFlag, error: { slot: ErrorSlot; fallback: string } | null, fn: () => Promise<void>) {
		if (this[busy]) return;
		this[busy] = true;
		if (error) this[error.slot] = null;
		try {
			await fn();
		} catch (e) {
			if (error) this[error.slot] = errorMessage(e, error.fallback);
		} finally {
			this[busy] = false;
		}
	}

	startManualRip = (driveId: string): Promise<void> =>
		this.#run('triggering', { slot: 'manualError', fallback: 'Manual rip failed' }, async () => {
			await triggerManual({ drive_id: driveId, session_id: this.selectedSessionId || null });
			this.selectedSessionId = '';
			void this.#refresh();
		});

	cancelScan = (driveId: string): Promise<void> =>
		this.#run('cancellingScan', { slot: 'cancelScanError', fallback: 'Cancel scan failed' }, async () => {
			await cancelDriveScan(driveId);
			void this.#refresh();
		});

	requestUnenroll = (): void => {
		this.unenrollError = null;
		this.confirmUnenrollOpen = true;
	};

	confirmUnenroll = (driveId: string): Promise<void> => {
		this.confirmUnenrollOpen = false;
		return this.#run('unenrolling', { slot: 'unenrollError', fallback: 'Unenroll failed' }, async () => {
			await unenrollDrive(driveId);
			await this.#refresh();
		});
	};

	cancelUnenroll = (): void => {
		this.confirmUnenrollOpen = false;
	};

	toggleUhd = (drive: Pick<DriveView, 'id' | 'uhd_capable'>): Promise<void> =>
		this.#run('togglingUhd', null, async () => {
			await updateDrive(drive.id, { uhd_capable: !drive.uhd_capable });
			void this.#refresh();
		});

	// '' = no mode of its own: follow the global auto-rip default (null on the wire).
	setMode = (driveId: string, next: string): Promise<void> =>
		this.#run('togglingMode', null, async () => {
			await updateDrive(driveId, { drive_mode: next === '' ? null : (next as 'auto' | 'manual') });
			void this.#refresh();
		});
}
