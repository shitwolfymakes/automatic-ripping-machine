import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import StatusStrip from '../StatusStrip.svelte';

describe('StatusStrip', () => {
	afterEach(() => cleanup());

	it('renders title, detail and the server message in mono as a status region', () => {
		renderComponent(StatusStrip, {
			props: {
				tone: 'danger',
				title: "The ripper for this drive didn't start.",
				detail: 'Other drives are not affected.',
				message: 'device /dev/sr2 is busy'
			}
		});
		const region = screen.getByRole('status');
		expect(region).toHaveAttribute('data-tone', 'danger');
		expect(region).toHaveTextContent("The ripper for this drive didn't start.");
		expect(screen.getByText('device /dev/sr2 is busy')).toHaveClass('mono');
	});

	it.each([
		['ok', 'pass'],
		['warning', 'caution'],
		['danger', 'fail'],
		['busy', 'busy']
	] as const)('marked: draws a 16px StatusMark for %s in place of the tone glyph', (tone, result) => {
		const { container } = renderComponent(StatusStrip, { props: { tone, title: 'State', marked: true } });
		const mark = container.querySelector('.status-mark');
		expect(mark).toHaveAttribute('data-result', result);
		expect(mark).toHaveAttribute('data-size', 'md');
		expect(container.querySelector('.status-strip-line > svg')).toBeNull();
	});

	it('publishes data-status-strip for schemes, and data-marked only when marked', () => {
		const plain = renderComponent(StatusStrip, { props: { tone: 'ok', title: 'Ready' } });
		expect(plain.container.querySelector('[data-status-strip]')).toHaveAttribute('data-tone', 'ok');
		expect(plain.container.querySelector('[data-marked]')).toBeNull();
		cleanup();
		const marked = renderComponent(StatusStrip, { props: { tone: 'ok', title: 'Ready', marked: true } });
		expect(marked.container.querySelector('[data-status-strip][data-marked]')).not.toBeNull();
	});

	it('marked: a muted strip has no mark and keeps its info glyph', () => {
		const { container } = renderComponent(StatusStrip, {
			props: { tone: 'muted', title: 'Nothing yet', marked: true }
		});
		expect(container.querySelector('.status-mark')).toBeNull();
		expect(container.querySelector('svg[data-icon="info"]')).not.toBeNull();
	});

	it('unmarked strips keep their tone glyph and draw no mark', () => {
		const { container } = renderComponent(StatusStrip, { props: { tone: 'ok', title: 'Ripper started' } });
		expect(container.querySelector('.status-mark')).toBeNull();
		expect(container.querySelector('svg[data-icon="check-circle"]')).not.toBeNull();
	});

	it('spins a loader while busy', () => {
		const { container } = renderComponent(StatusStrip, { props: { tone: 'busy', title: 'Starting ripper...' } });
		expect(container.querySelector('svg[data-icon="loader"]')).toHaveClass('spin');
	});

	it('shows a still check once ok', () => {
		const { container } = renderComponent(StatusStrip, { props: { tone: 'ok', title: 'Ripper started' } });
		expect(container.querySelector('svg[data-icon="check-circle"]')).not.toHaveClass('spin');
	});

	it('shows a progress bar only when asked', () => {
		const { container } = renderComponent(StatusStrip, {
			props: { tone: 'busy', title: 'Starting ripper...', progress: true }
		});
		expect(container.querySelector('.status-strip-bar')).not.toBeNull();
	});
});
