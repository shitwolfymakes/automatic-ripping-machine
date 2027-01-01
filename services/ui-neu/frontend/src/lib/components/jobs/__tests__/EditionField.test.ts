import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent, waitFor } from '$lib/testing/render';
import { updateTrack } from '$lib/api/jobs';
import EditionField from '../EditionField.svelte';
import { editionClear, editionEdited, editionLocked } from '$lib/jobs/edition';

vi.mock('$lib/api/jobs', () => ({ updateTrack: vi.fn() }));

beforeEach(() => {
	vi.mocked(updateTrack).mockResolvedValue({} as never);
});
afterEach(() => {
	cleanup();
	vi.clearAllMocks();
});

function show(edition: string | null, canEdit = true, withCallback = true, edited = false, locked = false) {
	const onsaved = vi.fn();
	renderComponent(EditionField, {
		props: {
			jobId: 'job_1',
			trackId: 'trk_1',
			edition,
			edited,
			canEdit,
			locked,
			onsaved: withCallback ? onsaved : undefined
		}
	});
	return onsaved;
}

const box = () => screen.getByRole('textbox', { name: 'Edition name' });

async function type(value: string) {
	await fireEvent.input(box(), { target: { value } });
	await fireEvent.keyDown(box(), { key: 'Enter' });
}

describe('EditionField', () => {
	it('shows the edition in a text box', () => {
		show('Theatrical cut');
		expect(box()).toHaveValue('Theatrical cut');
		expect(screen.queryByText('Edited')).toBeNull();
		expect(screen.queryByText('Edition')).toBeNull();
	});

	it('shows an empty box with a placeholder when there is no edition', () => {
		show(null);
		expect(box()).toHaveValue('');
		expect(box()).toHaveAttribute('placeholder', 'No edition');
	});

	it('saves the typed name and tells the owner', async () => {
		const onsaved = show(null);
		await type(" Director's Cut ");
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { edition: "Director's Cut" }));
		await waitFor(() => expect(onsaved).toHaveBeenCalled());
	});

	it('saves on leaving the box, only when changed', async () => {
		show('Theatrical');
		await fireEvent.blur(box());
		expect(updateTrack).not.toHaveBeenCalled();
		await fireEvent.input(box(), { target: { value: 'Extended' } });
		await fireEvent.blur(box());
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { edition: 'Extended' }));
		await fireEvent.blur(box());
		expect(updateTrack).toHaveBeenCalledTimes(1);
	});

	it("clears the disc's name when the box is emptied, as it has nothing to revert to", async () => {
		show('Theatrical');
		await type('');
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', editionClear()));
		expect(box()).toHaveValue('');
	});

	it("reverts an operator's name when the box is emptied, showing it until the disc's name arrives", async () => {
		show("Director's Cut", true, true, true);
		await type('');
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { revert_fields: ['edition'] }));
		expect(box()).toHaveValue("Director's Cut");
		await fireEvent.blur(box());
		expect(updateTrack).toHaveBeenCalledTimes(1);
	});

	it('saves without an owner callback', async () => {
		show(null, true, false);
		await type('Theatrical');
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { edition: 'Theatrical' }));
	});

	it('Escape puts back the saved name', async () => {
		show('Theatrical');
		await fireEvent.input(box(), { target: { value: 'Typed' } });
		await fireEvent.keyDown(box(), { key: 'Escape' });
		expect(box()).toHaveValue('Theatrical');
		await fireEvent.blur(box());
		expect(updateTrack).not.toHaveBeenCalled();
	});

	it('ignores other keys', async () => {
		show('Theatrical');
		await fireEvent.input(box(), { target: { value: 'Typed' } });
		await fireEvent.keyDown(box(), { key: 'a' });
		expect(updateTrack).not.toHaveBeenCalled();
	});
});

describe('EditionField, the reload after a save', () => {
	function mount(edition: string | null, edited = false) {
		const { rerender } = renderComponent(EditionField, {
			props: { jobId: 'job_1', trackId: 'trk_1', edition, edited, canEdit: true }
		});
		return (next: string | null, nextEdited = false) =>
			rerender({ jobId: 'job_1', trackId: 'trk_1', edition: next, edited: nextEdited, canEdit: true });
	}

	it('follows a name saved elsewhere while nothing is typed', async () => {
		const reload = mount('Theatrical');
		await reload('Extended');
		expect(box()).toHaveValue('Extended');
	});

	it('shows the name as it was saved, trimmed', async () => {
		const reload = mount(null);
		await type(' Extended ');
		await waitFor(() => expect(updateTrack).toHaveBeenCalledTimes(1));
		await reload('Extended', true);
		expect(box()).toHaveValue('Extended');
	});

	it('keeps text typed after Enter, and saves it on leaving the box', async () => {
		const reload = mount(null);
		await type('Extended');
		await fireEvent.input(box(), { target: { value: 'Extended Cut' } });
		await reload('Extended', true);
		expect(box()).toHaveValue('Extended Cut');
		await fireEvent.blur(box());
		await waitFor(() => expect(updateTrack).toHaveBeenLastCalledWith('job_1', 'trk_1', { edition: 'Extended Cut' }));
	});

	it('keeps text being typed when the name changes elsewhere', async () => {
		const reload = mount('Theatrical');
		await fireEvent.input(box(), { target: { value: 'Typed' } });
		await reload('Extended');
		expect(box()).toHaveValue('Typed');
	});

	it("shows the disc's name once a revert from the emptied box brings it", async () => {
		const reload = mount("Director's Cut", true);
		await type('');
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { revert_fields: ['edition'] }));
		await reload('Extended');
		expect(box()).toHaveValue('Extended');
	});

	it('sends a name again after the reload that answered its save', async () => {
		const reload = mount('Theatrical');
		await type('Extended');
		await reload('Extended', true);
		await reload('Theatrical');
		await type('Extended');
		await waitFor(() => expect(updateTrack).toHaveBeenCalledTimes(2));
	});
});

describe('EditionField, revert and clear', () => {
	it('offers only Clear for a name the disc gave', () => {
		show('Theatrical');
		expect(screen.queryByRole('button', { name: "Revert to the disc's edition name" })).toBeNull();
		expect(screen.getByRole('button', { name: 'Clear edition name' })).toBeInTheDocument();
	});

	it('reverts an operator edit to the disc name', async () => {
		const onsaved = show("Director's Cut", true, true, true);
		await fireEvent.click(screen.getByRole('button', { name: "Revert to the disc's edition name" }));
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { revert_fields: ['edition'] }));
		await waitFor(() => expect(onsaved).toHaveBeenCalled());
	});

	it('clears the name with an empty edition, which wins over the disc name', async () => {
		const onsaved = show('Theatrical');
		await fireEvent.click(screen.getByRole('button', { name: 'Clear edition name' }));
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith('job_1', 'trk_1', { edition: '' }));
		await waitFor(() => expect(onsaved).toHaveBeenCalled());
		expect(box()).toHaveValue('');
	});

	it('clears without an owner callback', async () => {
		show('Theatrical', true, false);
		await fireEvent.click(screen.getByRole('button', { name: 'Clear edition name' }));
		await waitFor(() => expect(updateTrack).toHaveBeenCalledTimes(1));
	});

	it('pressing a button does not take focus from the box', () => {
		show('Theatrical', true, true, true);
		for (const name of ['Clear edition name', "Revert to the disc's edition name"]) {
			const press = new MouseEvent('mousedown', { bubbles: true, cancelable: true });
			screen.getByRole('button', { name }).dispatchEvent(press);
			expect(press.defaultPrevented).toBe(true);
		}
	});

	it('clear wins over a pending typed edition', async () => {
		let release!: () => void;
		vi.mocked(updateTrack).mockImplementationOnce(() => new Promise((r) => (release = () => r({} as never))));
		show('Theatrical');
		await fireEvent.input(box(), { target: { value: 'Typed' } });
		await fireEvent.blur(box());
		await fireEvent.click(screen.getByRole('button', { name: 'Clear edition name' }));
		expect(updateTrack).toHaveBeenCalledTimes(1);
		release();
		await waitFor(() => expect(updateTrack).toHaveBeenCalledTimes(2));
		expect(vi.mocked(updateTrack).mock.calls[1][2]).toEqual(editionClear());
	});

	it('shows a failed save and keeps the row', async () => {
		vi.mocked(updateTrack).mockRejectedValueOnce(new Error('boom'));
		show('Theatrical');
		await fireEvent.click(screen.getByRole('button', { name: 'Clear edition name' }));
		expect(await screen.findByText('boom')).toBeInTheDocument();
		expect(box()).toBeInTheDocument();
	});

	it('after a failed save, the same name can be sent again and Escape puts back the saved one', async () => {
		vi.mocked(updateTrack).mockRejectedValueOnce(new Error('boom'));
		show('Theatrical');
		await type("Director's Cut");
		expect(await screen.findByText('boom')).toBeInTheDocument();
		await fireEvent.keyDown(box(), { key: 'Enter' });
		await waitFor(() => expect(updateTrack).toHaveBeenCalledTimes(2));
		vi.mocked(updateTrack).mockRejectedValueOnce(new Error('boom'));
		await type('Other');
		await waitFor(() => expect(updateTrack).toHaveBeenCalledTimes(3));
		await screen.findByText('boom');
		await fireEvent.keyDown(box(), { key: 'Escape' });
		expect(box()).toHaveValue('Theatrical');
	});

	it('a failed Clear puts the saved name back in the box', async () => {
		vi.mocked(updateTrack).mockRejectedValueOnce(new Error('boom'));
		show('Theatrical');
		await fireEvent.click(screen.getByRole('button', { name: 'Clear edition name' }));
		await screen.findByText('boom');
		expect(box()).toHaveValue('Theatrical');
	});

	it('keeps the buttons pressable while a save runs, so a keyboard Clear is not lost', async () => {
		vi.mocked(updateTrack).mockImplementationOnce(() => new Promise(() => {}));
		show('Theatrical', true, true, true);
		await type('Typed');
		expect(screen.getByRole('button', { name: 'Clear edition name' })).not.toBeDisabled();
		expect(screen.getByRole('button', { name: "Revert to the disc's edition name" })).not.toBeDisabled();
	});

	it('a failed save does not stop the next one', async () => {
		vi.mocked(updateTrack).mockRejectedValueOnce(new Error('boom'));
		show('Theatrical');
		await type('One');
		expect(await screen.findByText('boom')).toBeInTheDocument();
		await type('Two');
		await waitFor(() => expect(updateTrack).toHaveBeenLastCalledWith('job_1', 'trk_1', { edition: 'Two' }));
	});
});

describe('EditionField, locked', () => {
	it('shows the edition as text when locked', () => {
		show('Theatrical cut', true, true, true, true);
		expect(screen.queryByRole('textbox')).toBeNull();
		expect(screen.getByText('Theatrical cut')).toBeInTheDocument();
		expect(screen.queryByRole('button')).toBeNull();
	});

	it('shows the edition as text without edit rights', () => {
		show('Theatrical cut', false, true, true);
		expect(screen.queryByRole('textbox')).toBeNull();
		expect(screen.getByText('Theatrical cut')).toBeInTheDocument();
		expect(screen.queryByRole('button')).toBeNull();
	});

	it('shows nothing for no edition when it cannot be edited', () => {
		show(null, false);
		expect(screen.queryByRole('textbox')).toBeNull();
		expect(document.body.textContent?.trim()).toBe('');
	});
});

describe('editionEdited', () => {
	it('is true only when the operator owns the edition', () => {
		expect(editionEdited({ identity_provenance: { edition: 'manual' } })).toBe(true);
		expect(editionEdited({ identity_provenance: { edition: 'thediscdb' } })).toBe(false);
		expect(editionEdited({ identity_provenance: null })).toBe(false);
		expect(editionEdited({})).toBe(false);
		expect(editionEdited(undefined)).toBe(false);
	});
});

describe('editionLocked', () => {
	const at = (status: string, state?: string) =>
		({ status, transcode_progress: state ? { state } : null }) as Parameters<typeof editionLocked>[0];

	it.each(['transcoding', 'done', 'done_partial', 'failed', 'cancelled'])(
		'is locked once the transcode is %s',
		(state) => {
			expect(editionLocked(at('ripped', state))).toBe(true);
		}
	);

	it.each(['awaiting_review', 'ripping', 'ripped'])('is open while %s with no transcode', (status) => {
		expect(editionLocked(at(status))).toBe(false);
	});
});
