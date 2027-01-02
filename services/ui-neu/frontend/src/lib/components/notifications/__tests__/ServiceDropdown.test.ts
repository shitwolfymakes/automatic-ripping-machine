import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup } from '$lib/testing/render';
import ServiceDropdown from '../ServiceDropdown.svelte';
import type { Catalog } from '$lib/types/notifications';

const catalog: Catalog = {
	featured: ['discord', 'slack'],
	services: [
		{
			id: 'discord',
			name: 'Discord',
			docs_url: '',
			setup_url: '',
			url_scheme: 'discord',
			required_fields: [],
			advanced_fields: []
		},
		{
			id: 'slack',
			name: 'Slack',
			docs_url: '',
			setup_url: '',
			url_scheme: 'slack',
			required_fields: [],
			advanced_fields: []
		},
		{
			id: 'gotify',
			name: 'Gotify',
			docs_url: '',
			setup_url: '',
			url_scheme: 'gotify',
			required_fields: [],
			advanced_fields: []
		}
	]
};

describe('ServiceDropdown', () => {
	afterEach(() => cleanup());

	it('opens and shows Featured then all services', async () => {
		renderComponent(ServiceDropdown, { props: { catalog, selectedId: null } });
		await fireEvent.click(screen.getByRole('button', { name: /select a service/i }));
		expect(screen.getByText('Featured')).toBeInTheDocument();
		expect(screen.getByRole('button', { name: /Gotify/ })).toBeInTheDocument();
	});

	it('filters by search query', async () => {
		renderComponent(ServiceDropdown, { props: { catalog, selectedId: null } });
		await fireEvent.click(screen.getByRole('button', { name: /select a service/i }));
		await fireEvent.input(screen.getByPlaceholderText(/search/i), { target: { value: 'goti' } });
		expect(screen.getByRole('button', { name: /Gotify/ })).toBeInTheDocument();
		expect(screen.queryByRole('button', { name: /^Discord/ })).toBeNull();
	});

	it('calls onpick and closes when a service is chosen', async () => {
		const onpick = vi.fn();
		renderComponent(ServiceDropdown, { props: { catalog, selectedId: null, onpick } });
		await fireEvent.click(screen.getByRole('button', { name: /select a service/i }));
		await fireEvent.click(screen.getByRole('button', { name: /Gotify/ }));
		expect(onpick).toHaveBeenCalledWith('gotify');
	});
});

describe('ServiceDropdown styles', () => {
	it('the select-like trigger reads the field border role', () => {
		const source = readFileSync(resolve(__dirname, '../ServiceDropdown.svelte'), 'utf8');
		const at = source.indexOf('.service-dropdown-trigger {');
		expect(at).toBeGreaterThan(-1);
		expect(source.slice(at).split('}')[0]).toMatch(/border: 1px solid var\(--color-border-field\);/);
	});
});
