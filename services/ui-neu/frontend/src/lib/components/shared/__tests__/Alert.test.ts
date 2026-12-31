// Open arms the coverage tool reports that are Svelte's, not the component's:
// the class attribute's interpolations compile to `(...) ?? ''`, and tone and
// class are always strings.
import { describe, it, expect, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import Alert from '../Alert.svelte';
import AlertHarness from './AlertHarness.svelte';

describe('Alert', () => {
	afterEach(cleanup);

	it.each([
		['info', 'info'],
		['warning', 'warning'],
		['danger', 'stop-octagon'],
		['success', 'check-circle']
	] as const)('draws the %s notice with a 20px %s before its content', (tone, icon) => {
		const { container } = renderComponent(AlertHarness, { props: { tone, body: 'Saved' } });
		const alert = container.querySelector('.alert')!;
		expect(alert).toHaveClass('alert', `alert-${tone}`);
		const glyph = alert.firstElementChild!;
		expect(glyph).toHaveAttribute('data-icon', icon);
		// Glyph adds h-4 w-4 when its class names no size, and Tailwind's
		// utilities layer beats the .alert-icon block rule, so the size is a class.
		expect(glyph).toHaveClass('alert-icon', 'h-5', 'w-5');
		expect(glyph).not.toHaveClass('h-4', 'w-4', 'spin');
		expect(alert.querySelector('.alert-content')).toHaveTextContent('Saved');
	});

	it('is an info notice by default', () => {
		const { container } = renderComponent(AlertHarness, { props: { body: 'Note' } });
		expect(container.querySelector('.alert')).toHaveClass('alert-info');
		expect(container.querySelector('svg')).toHaveAttribute('data-icon', 'info');
	});

	it('takes an icon of its own in place of the tone icon', () => {
		const { container } = renderComponent(AlertHarness, {
			props: { tone: 'warning', icon: 'pause-circle', body: 'Held' }
		});
		expect(container.querySelector('svg')).toHaveAttribute('data-icon', 'pause-circle');
	});

	it('writes the title above the body and none without one', () => {
		const { container } = renderComponent(AlertHarness, {
			props: { tone: 'danger', title: 'Failed', body: 'Disc unreadable' }
		});
		const title = container.querySelector('.alert-title')!;
		expect(title).toHaveTextContent('Failed');
		expect(title.nextElementSibling).toHaveTextContent('Disc unreadable');
		cleanup();
		renderComponent(AlertHarness, { props: { body: 'Plain' } });
		expect(document.querySelector('.alert-title')).toBeNull();
	});

	it('pads as a page-level banner at the lg size', () => {
		const { container } = renderComponent(AlertHarness, { props: { size: 'lg', body: 'Banner' } });
		expect(container.querySelector('.alert')).toHaveClass('alert-lg');
		cleanup();
		renderComponent(AlertHarness, { props: { body: 'Box' } });
		expect(document.querySelector('.alert')).not.toHaveClass('alert-lg');
	});

	it('carries extra classes and the attributes it is given on its root', () => {
		renderComponent(Alert, { props: { tone: 'danger', class: 'mb-3 my-hook', role: 'alert', 'data-testid': 'boom' } });
		const alert = screen.getByTestId('boom');
		expect(alert).toHaveClass('alert', 'alert-danger', 'mb-3', 'my-hook');
		expect(alert).toHaveAttribute('role', 'alert');
		expect(alert.querySelector('svg')).toHaveAttribute('data-icon', 'stop-octagon');
		const content = alert.querySelector('.alert-content')!;
		expect(content.children).toHaveLength(0);
		expect(content.textContent?.trim()).toBe('');
	});
});
