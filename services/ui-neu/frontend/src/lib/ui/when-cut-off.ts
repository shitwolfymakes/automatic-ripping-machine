// Gives an anchor the shared tooltip (tooltip.css) only while its text is cut off: the action adds a
// `.tooltip` copy of the text, hidden from screen readers since the anchor already holds it, and
// takes it away once the text fits. Escape puts the tooltip away until the pointer or focus leaves
// (WCAG 1.4.13: dismissible).

/** The element whose text may be cut off: the caller's, else the anchor's first `.truncate` child. */
function textOf(node: HTMLElement, target?: () => HTMLElement | null): HTMLElement | null {
	return target ? target() : node.querySelector<HTMLElement>('.truncate');
}

export function whenCutOff(node: HTMLElement, target?: () => HTMLElement | null): { destroy(): void } {
	let hovered = false;
	let tip: HTMLElement | null = null;

	const showTip = (copy: string) => {
		if (!tip) {
			tip = document.createElement('span');
			tip.className = 'tooltip';
			tip.setAttribute('aria-hidden', 'true');
			node.append(tip);
		}
		tip.textContent = copy;
	};
	const dropTip = () => {
		tip?.remove();
		tip = null;
	};
	const check = () => {
		const text = textOf(node, target);
		if (text && text.scrollWidth > text.clientWidth) {
			node.dataset.cutOff = 'true';
			showTip(String(text.textContent).replace(/\s+/g, ' ').trim());
		} else {
			delete node.dataset.cutOff;
			dropTip();
		}
	};
	const hide = () => node.setAttribute('data-tooltip-off', '');
	const show = () => node.removeAttribute('data-tooltip-off');
	const onKey = (e: KeyboardEvent) => {
		if (e.key === 'Escape') hide();
	};
	const onPageKey = (e: KeyboardEvent) => {
		if (hovered && e.key === 'Escape') hide();
	};
	const onEnter = () => (hovered = true);
	const onLeave = () => {
		hovered = false;
		show();
	};

	const text = textOf(node, target);
	// Older browsers (and the test DOM) have no ResizeObserver: the text is then measured once, on mount.
	const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(check);
	if (text) observer?.observe(text);
	check();
	node.addEventListener('keydown', onKey);
	node.addEventListener('mouseenter', onEnter);
	node.addEventListener('mouseleave', onLeave);
	node.addEventListener('focusout', show);
	document.addEventListener('keydown', onPageKey);

	return {
		destroy() {
			observer?.disconnect();
			dropTip();
			node.removeEventListener('keydown', onKey);
			node.removeEventListener('mouseenter', onEnter);
			node.removeEventListener('mouseleave', onLeave);
			node.removeEventListener('focusout', show);
			document.removeEventListener('keydown', onPageKey);
		}
	};
}
