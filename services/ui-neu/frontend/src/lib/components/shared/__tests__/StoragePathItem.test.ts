import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, cleanup, within } from '$lib/testing/render';
import type { PathStatus, StorageRoot } from '$lib/types/api.gen';
import StoragePathItem from '../StoragePathItem.svelte';

const folder = (over: Partial<PathStatus> = {}): PathStatus => ({
	name: 'MEDIA_ROOT',
	path: '/media',
	exists: true,
	writable: true,
	...over
});
const root = (over: Partial<StorageRoot> = {}): StorageRoot => ({
	names: ['MEDIA_ROOT'],
	paths: ['/media'],
	total_gb: 1000,
	used_gb: 249,
	free_gb: 750.6,
	percent: 25,
	...over
});

describe('StoragePathItem', () => {
	afterEach(() => cleanup());

	it('shows a writable folder as ok with no fix footer', () => {
		renderComponent(StoragePathItem, { props: { folder: folder(), storage: null } });
		const card = screen.getByTestId('system-health-path');
		expect(card).toHaveAttribute('data-status', 'ok');
		expect(within(card).getByText('OK')).toBeInTheDocument();
		expect(within(card).getByText('Exists')).toBeInTheDocument();
		expect(within(card).getByText('Writable')).toBeInTheDocument();
		expect(within(card).queryByText(/Run this on the server/)).toBeNull();
		expect(within(card).queryByText(/Set ARM_HOST_/)).toBeNull();
	});

	it('marks the Exists and Writable chips with a pass or fail dot, never a bare glyph', () => {
		renderComponent(StoragePathItem, { props: { folder: folder({ writable: false }), storage: null } });
		const card = screen.getByTestId('system-health-path');
		const exists = within(card).getByText('Exists');
		expect(exists.querySelector('.status-mark')).toHaveAttribute('data-result', 'pass');
		const writable = within(card).getByText('Not writable');
		expect(writable.querySelector('.status-mark')).toHaveAttribute('data-result', 'fail');
		expect(card.querySelector('.chip > svg')).toBeNull();
		cleanup();
		renderComponent(StoragePathItem, { props: { folder: folder({ exists: false, writable: false }), storage: null } });
		expect(screen.getByText('Missing').querySelector('.status-mark')).toHaveAttribute('data-result', 'fail');
	});

	it('offers the chown command for a read-only folder with a host path', () => {
		renderComponent(StoragePathItem, {
			props: {
				folder: folder({ writable: false, host_path: '/srv/media', uid: 1000, gid: 1001 }),
				storage: null
			}
		});
		const card = screen.getByTestId('system-health-path');
		expect(card).toHaveAttribute('data-status', 'warning');
		expect(within(card).getByText('Problem')).toBeInTheDocument();
		expect(within(card).getByText('Not writable')).toBeInTheDocument();
		expect(within(card).getByText('/srv/media')).toBeInTheDocument();
		expect(within(card).getByText('sudo chown -R 1000:1001 /srv/media')).toBeInTheDocument();
	});

	it('tells a missing folder with a host path to be created or mounted, not chowned', () => {
		renderComponent(StoragePathItem, {
			props: {
				folder: folder({
					name: 'STAGING_ROOT',
					path: '/staging',
					exists: false,
					writable: false,
					host_path: '/mnt/nas/arm-staging',
					uid: 1000,
					gid: 1000
				}),
				storage: null
			}
		});
		const card = screen.getByTestId('system-health-path');
		expect(card).toHaveAttribute('data-status', 'error');
		expect(within(card).getByText('/mnt/nas/arm-staging')).toBeInTheDocument();
		expect(within(card).getByText(/ARM cannot see this folder\./)).toBeInTheDocument();
		expect(within(card).getByText(/mounted into the backend container, then restart ARM\./)).toBeInTheDocument();
		expect(card.textContent).not.toContain('chown');
	});

	it('shows the .env hint for a missing folder without a host path', () => {
		renderComponent(StoragePathItem, {
			props: { folder: folder({ exists: false, writable: false }), storage: null }
		});
		const card = screen.getByTestId('system-health-path');
		expect(card).toHaveAttribute('data-status', 'error');
		expect(within(card).getByText('Missing')).toBeInTheDocument();
		expect(
			within(card).getByText('Set ARM_HOST_*_PATH in .env so ARM can name the folder to fix.')
		).toBeInTheDocument();
	});

	it('shows the rounded free space from the matching storage root', () => {
		renderComponent(StoragePathItem, { props: { folder: folder(), storage: [root()] } });
		expect(screen.getByText('751 GB free')).toBeInTheDocument();
	});

	it('shows Measuring... with no storage', () => {
		renderComponent(StoragePathItem, { props: { folder: folder(), storage: null } });
		expect(screen.getByText('Measuring...')).toBeInTheDocument();
	});

	it('shows Measuring... when no storage root has the folder name', () => {
		renderComponent(StoragePathItem, {
			props: { folder: folder(), storage: [root({ names: ['RAW_ROOT'] })] }
		});
		expect(screen.getByText('Measuring...')).toBeInTheDocument();
	});

	it('shows a known root by its label with its help line', () => {
		renderComponent(StoragePathItem, { props: { folder: folder(), storage: null } });
		expect(screen.getByText('Media library')).toBeInTheDocument();
		expect(screen.getByText('Finished files are filed here.')).toBeInTheDocument();
	});

	it('shows an unknown root by its name with an empty help line', () => {
		renderComponent(StoragePathItem, {
			props: { folder: folder({ name: 'CUSTOM_ROOT', path: '/custom' }), storage: null }
		});
		const card = screen.getByTestId('system-health-path');
		expect(within(card).getByText('CUSTOM_ROOT')).toBeInTheDocument();
		expect(within(card).queryByText('Finished files are filed here.')).toBeNull();
	});

	it.each([
		['inside_raw', 'Inside raw (hard links)'],
		['same_device', 'Same disk as raw (copies)'],
		['separate_device', 'Separate disk']
	] as const)('shows the staging placement chip for %s', (placement, text) => {
		renderComponent(StoragePathItem, {
			props: { folder: folder({ name: 'STAGING_ROOT', path: '/staging', placement }), storage: null }
		});
		const card = screen.getByTestId('system-health-path');
		expect(within(card).getByText('Staging')).toBeInTheDocument();
		expect(within(card).getByText(text)).toBeInTheDocument();
	});

	it("says staging shares raw's disk instead of a free figure unless it has its own", () => {
		const staging = (placement: PathStatus['placement']) => ({
			folder: folder({ name: 'STAGING_ROOT', path: '/staging', placement }),
			storage: [root({ names: ['STAGING_ROOT'], free_gb: 12 })]
		});
		const shared = renderComponent(StoragePathItem, { props: staging('same_device') });
		expect(screen.getByText("Shares raw's disk")).toBeInTheDocument();
		shared.unmount();
		renderComponent(StoragePathItem, { props: staging('separate_device') });
		expect(screen.getByText('12 GB free')).toBeInTheDocument();
	});

	it('shows no placement chip without a placement', () => {
		renderComponent(StoragePathItem, { props: { folder: folder(), storage: null } });
		expect(screen.queryByText(/raw/i)).toBeNull();
	});
});
