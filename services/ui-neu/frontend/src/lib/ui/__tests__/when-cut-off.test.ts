import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { whenCutOff } from '../when-cut-off';

let observed: (() => void) | null = null;
const disconnect = vi.fn();

class FakeObserver {
	constructor(cb: () => void) {
		observed = cb;
	}
	observe() {}
	disconnect() {
		disconnect();
	}
}

/** An anchor holding a `.truncate` text whose widths the test sets. */
function anchorWith(scroll: number, client: number) {
	const anchor = document.createElement('span');
	const text = document.createElement('span');
	text.className = 'truncate';
	anchor.append(text);
	document.body.append(anchor);
	const widths = (s: number, c: number) => {
		Object.defineProperty(text, 'scrollWidth', { value: s, configurable: true });
		Object.defineProperty(text, 'clientWidth', { value: c, configurable: true });
	};
	widths(scroll, client);
	return { anchor, text, widths };
}

beforeEach(() => {
	observed = null;
	disconnect.mockClear();
	vi.stubGlobal('ResizeObserver', FakeObserver);
});
afterEach(() => {
	vi.unstubAllGlobals();
	document.body.innerHTML = '';
});

describe('whenCutOff', () => {
	it('marks the anchor when the text is wider than its box', () => {
		const { anchor } = anchorWith(300, 100);
		whenCutOff(anchor);
		expect(anchor.dataset.cutOff).toBe('true');
	});

	it('leaves the anchor unmarked when the text fits', () => {
		const { anchor } = anchorWith(100, 100);
		whenCutOff(anchor);
		expect(anchor.dataset.cutOff).toBeUndefined();
	});

	it('drops the mark when the text fits after a resize', () => {
		const { anchor, widths } = anchorWith(300, 100);
		whenCutOff(anchor);
		widths(100, 100);
		observed?.();
		expect(anchor.dataset.cutOff).toBeUndefined();
	});

	it('checks the element the caller names', () => {
		const { anchor } = anchorWith(100, 100);
		const other = document.createElement('span');
		Object.defineProperty(other, 'scrollWidth', { value: 500 });
		Object.defineProperty(other, 'clientWidth', { value: 50 });
		whenCutOff(anchor, () => other);
		expect(anchor.dataset.cutOff).toBe('true');
	});

	it('marks nothing when there is no text to check', () => {
		const anchor = document.createElement('span');
		whenCutOff(anchor);
		expect(anchor.dataset.cutOff).toBeUndefined();
	});

	it('Escape hides the tooltip until the pointer leaves', () => {
		const { anchor } = anchorWith(300, 100);
		whenCutOff(anchor);
		anchor.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
		expect(anchor.hasAttribute('data-tooltip-off')).toBe(true);
		anchor.dispatchEvent(new MouseEvent('mouseleave'));
		expect(anchor.hasAttribute('data-tooltip-off')).toBe(false);
	});

	it('Escape on the page hides the tooltip of the hovered anchor, and focus leaving brings it back', () => {
		const { anchor } = anchorWith(300, 100);
		whenCutOff(anchor);
		anchor.dispatchEvent(new MouseEvent('mouseenter'));
		document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
		expect(anchor.hasAttribute('data-tooltip-off')).toBe(true);
		anchor.dispatchEvent(new FocusEvent('focusout'));
		expect(anchor.hasAttribute('data-tooltip-off')).toBe(false);
	});

	it('ignores other keys, and Escape while not hovered', () => {
		const { anchor } = anchorWith(300, 100);
		whenCutOff(anchor);
		anchor.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
		document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
		expect(anchor.hasAttribute('data-tooltip-off')).toBe(false);
	});

	it('destroy disconnects the observer and stops listening', () => {
		const { anchor } = anchorWith(300, 100);
		const action = whenCutOff(anchor);
		action.destroy();
		expect(disconnect).toHaveBeenCalledTimes(1);
		anchor.dispatchEvent(new MouseEvent('mouseenter'));
		document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
		expect(anchor.hasAttribute('data-tooltip-off')).toBe(false);
	});
});
