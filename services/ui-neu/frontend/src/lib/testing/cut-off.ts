// Makes every element measure as wider than its box, so whenCutOff treats its text as cut off.
// Returns the undo; `scrollWidth` lives on Element.prototype, so the undo drops the HTMLElement stub.
export function measureAsCutOff(): () => void {
	Object.defineProperty(HTMLElement.prototype, 'scrollWidth', { configurable: true, get: () => 500 });
	return () => {
		delete (HTMLElement.prototype as { scrollWidth?: number }).scrollWidth;
	};
}
