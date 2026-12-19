// Marks a tooltip anchor when its text is cut off, so the shared tooltip (.has-tooltip-when-cut) shows only
// then, and lets Escape put the tooltip away until the pointer or focus leaves (WCAG 1.4.13: dismissible).

/** The element whose text may be cut off: the caller's, else the anchor's first `.truncate` child. */
function textOf(node: HTMLElement, target?: () => HTMLElement | null): HTMLElement | null {
	return target ? target() : node.querySelector<HTMLElement>('.truncate');
}

export function whenCutOff(node: HTMLElement, target?: () => HTMLElement | null): { destroy(): void } {
	let hovered = false;

	const check = () => {
		const text = textOf(node, target);
		if (text && text.scrollWidth > text.clientWidth) node.dataset.cutOff = 'true';
		else delete node.dataset.cutOff;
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
	const observer = new ResizeObserver(check);
	if (text) observer.observe(text);
	check();
	node.addEventListener('keydown', onKey);
	node.addEventListener('mouseenter', onEnter);
	node.addEventListener('mouseleave', onLeave);
	node.addEventListener('focusout', show);
	document.addEventListener('keydown', onPageKey);

	return {
		destroy() {
			observer.disconnect();
			node.removeEventListener('keydown', onKey);
			node.removeEventListener('mouseenter', onEnter);
			node.removeEventListener('mouseleave', onLeave);
			node.removeEventListener('focusout', show);
			document.removeEventListener('keydown', onPageKey);
		}
	};
}
