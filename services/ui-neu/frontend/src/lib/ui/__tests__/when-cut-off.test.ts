import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { whenCutOff } from '../when-cut-off';

let observed: (() => void) | null = null;
let observedCount = 0;
const unobserved: Element[] = [];
const disconnect = vi.fn();

class FakeObserver {
	constructor(cb: () => void) {
		observed = cb;
	}
	observe() {
		observedCount++;
	}
	unobserve(el: Element) {
		unobserved.push(el);
	}
	disconnect() {
		disconnect();
	}
}

/** An anchor holding a `.truncate` text whose widths the test sets. */
function anchorWith(scroll: number, client: number) {
	const anchor = document.createElement('span');
	const text = document.createElement('span');
	text.className = 'truncate';
	text.textContent = '  The Lord of the Rings:\n The Return of the King ';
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
	observedCount = 0;
	unobserved.length = 0;
	disconnect.mockClear();
	vi.stubGlobal('ResizeObserver', FakeObserver);
});
afterEach(() => {
	vi.unstubAllGlobals();
	document.body.innerHTML = '';
});

describe('whenCutOff', () => {
	const tipOf = (anchor: HTMLElement) => anchor.querySelector<HTMLElement>('.tooltip');

	it('gives the anchor a hidden tooltip copy of the text when it is cut off', () => {
		const { anchor } = anchorWith(300, 100);
		whenCutOff(anchor);
		expect(anchor.dataset.cutOff).toBe('true');
		expect(tipOf(anchor)).toHaveAttribute('aria-hidden', 'true');
		expect(tipOf(anchor)?.textContent).toBe('The Lord of the Rings: The Return of the King');
	});

	it('adds no tooltip when the text fits', () => {
		const { anchor } = anchorWith(100, 100);
		whenCutOff(anchor);
		expect(anchor.dataset.cutOff).toBeUndefined();
		expect(tipOf(anchor)).toBeNull();
	});

	it('drops the tooltip when the text fits after a resize', () => {
		const { anchor, widths } = anchorWith(300, 100);
		whenCutOff(anchor);
		widths(100, 100);
		observed?.();
		expect(anchor.dataset.cutOff).toBeUndefined();
		expect(tipOf(anchor)).toBeNull();
	});

	it('keeps one tooltip, with the new text, across resizes while cut off', () => {
		const { anchor, text } = anchorWith(300, 100);
		whenCutOff(anchor);
		text.textContent = 'Shorter';
		observed?.();
		expect(anchor.querySelectorAll('.tooltip')).toHaveLength(1);
		expect(tipOf(anchor)?.textContent).toBe('Shorter');
	});

	it('re-reads the text when its key changes, with no resize', () => {
		const { anchor, text } = anchorWith(300, 100);
		const action = whenCutOff(anchor, 'old');
		text.textContent = 'A new long title';
		action.update('new');
		expect(tipOf(anchor)?.textContent).toBe('A new long title');
	});

	it('stops watching a title element that was swapped or removed', () => {
		const { anchor, text } = anchorWith(300, 100);
		const action = whenCutOff(anchor, 'a');
		const next = document.createElement('span');
		next.className = 'truncate';
		next.textContent = 'Next';
		text.replaceWith(next);
		action.update('b');
		expect(unobserved).toEqual([text]);
		expect(tipOf(anchor)).toBeNull();
		next.remove();
		action.update(null);
		expect(unobserved).toEqual([text, next]);
		expect(tipOf(anchor)).toBeNull();
	});

	it('finds a title that appears after mount', () => {
		const anchor = document.createElement('span');
		const action = whenCutOff(anchor, null);
		expect(tipOf(anchor)).toBeNull();
		const text = document.createElement('span');
		text.className = 'truncate';
		text.textContent = 'Applied';
		Object.defineProperty(text, 'scrollWidth', { value: 300 });
		Object.defineProperty(text, 'clientWidth', { value: 100 });
		anchor.append(text);
		action.update('Applied');
		expect(tipOf(anchor)?.textContent).toBe('Applied');
		expect(observedCount).toBe(1);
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

	it('still marks the anchor where the browser has no ResizeObserver', () => {
		vi.stubGlobal('ResizeObserver', undefined);
		const { anchor } = anchorWith(300, 100);
		const action = whenCutOff(anchor);
		expect(anchor.dataset.cutOff).toBe('true');
		action.destroy();
	});

	it('destroy disconnects the observer, removes the tooltip and stops listening', () => {
		const { anchor } = anchorWith(300, 100);
		const action = whenCutOff(anchor);
		action.destroy();
		expect(disconnect).toHaveBeenCalledTimes(1);
		expect(tipOf(anchor)).toBeNull();
		anchor.dispatchEvent(new MouseEvent('mouseenter'));
		document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
		expect(anchor.hasAttribute('data-tooltip-off')).toBe(false);
	});
});
