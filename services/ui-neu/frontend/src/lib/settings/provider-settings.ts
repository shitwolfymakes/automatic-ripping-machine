// Each metadata provider's own settings (`ConfigView.provider_settings`), as the schema-driven settings forms edit
// them. The settings schema has one `provider_settings` field standing for all of them; the provider list
// (GET /api/metadata/providers) states each provider's fields, so the forms render a provider's settings with no
// provider named here. A provider setting is a form field keyed `provider_settings.<provider id>.<field>`.
import type { ConfigFieldMeta, ProviderView, ProviderSettingField, SettingsGroup } from '$lib/types/api.gen';
import { HIDDEN_SECRET } from '$lib/api/config';
import type { DocsLink } from '$lib/docs/field-docs';
import { providerById } from '$lib/stores/metadata-providers.svelte';

/** The config key holding every provider's settings, and the schema field standing for them. */
export const PROVIDER_SETTINGS = 'provider_settings';
const PREFIX = `${PROVIDER_SETTINGS}.`;

/** Provider id -> that provider's settings, by field name. */
export type ProviderSettingsValues = Record<string, Record<string, unknown>>;

/** The group a disc database's switch renders in (the Identity card's disc database step). */
const DISC_DATABASE_GROUP = 'Identification';

/** How the form renders each kind of provider setting. */
const FORM_TYPE: Record<ProviderSettingField['type'], string> = {
	secret: 'string',
	string: 'string',
	url: 'string',
	bool: 'bool',
	int: 'int',
	datetime: 'string'
};

export function providerFieldKey(providerId: string, name: string): string {
	return `${PREFIX}${providerId}.${name}`;
}

/** The provider and field a form key names; null for a key that is no provider setting. */
export function parseProviderFieldKey(key: string): { provider: string; name: string } | null {
	if (!key.startsWith(PREFIX)) return null;
	const [provider, name, ...rest] = key.slice(PREFIX.length).split('.');
	return provider && name && rest.length === 0 ? { provider, name } : null;
}

/** The listed provider and settings field a form key names; undefined for any other key. */
export function providerSetting(key: string): { provider: ProviderView; field: ProviderSettingField } | undefined {
	const parsed = parseProviderFieldKey(key);
	const provider = parsed ? providerById(parsed.provider) : undefined;
	const field = provider?.settings_fields.find((f) => f.name === parsed?.name);
	return provider && field ? { provider, field } : undefined;
}

/** The documentation a provider setting's `doc_url` names (an https URL, or an ARM docs page with an optional
 *  `#section`); null for a provider setting with none, undefined for a key that is no provider setting (whose docs
 *  come from the field docs registry). */
export function providerDocsLink(key: string): DocsLink | null | undefined {
	const found = providerSetting(key);
	if (!found) return undefined;
	const url = found.field.doc_url;
	if (!url) return null;
	if (url.startsWith('https://')) return { type: 'external', url };
	const [page, section] = url.split('#');
	return section ? { type: 'internal', page, section } : { type: 'internal', page };
}

/** The disc kinds a disc database's switch applies to; undefined for any other field. */
export function discKindsOf(key: string): string[] | undefined {
	return providerSetting(key)?.field.disc_kinds ?? undefined;
}

function fieldMeta(provider: ProviderView, field: ProviderSettingField, anchor: ConfigFieldMeta): ConfigFieldMeta {
	const secret = field.type === 'secret';
	return {
		key: providerFieldKey(provider.id, field.name),
		group: field.disc_kinds ? DISC_DATABASE_GROUP : anchor.group,
		tier: secret ? 'secret' : anchor.tier,
		label: field.label,
		help: field.help ?? '',
		type: FORM_TYPE[field.type],
		editable: anchor.editable,
		// The setup walkthrough asks for the API keys where the schema places the provider settings.
		setup_step: secret ? anchor.setup_step : null,
		setup_order: secret ? anchor.setup_order : null,
		signup_url: field.signup_url
	};
}

/** Every provider's settings a form edits, as schema fields, in provider then declaration order. A read-only one
 * (state the provider writes itself, a value from the environment) is not edited here. */
export function providerFieldMetas(providers: ProviderView[], anchor: ConfigFieldMeta): ConfigFieldMeta[] {
	return providers.flatMap((p) => p.settings_fields.filter((f) => !f.read_only).map((f) => fieldMeta(p, f, anchor)));
}

/** `groups` with the `provider_settings` field replaced by every provider's own settings fields: a disc
 * database's switch joins the Identification group, the rest stay in the provider settings field's group. */
export function expandProviderSettings(groups: SettingsGroup[], providers: ProviderView[]): SettingsGroup[] {
	const anchor = groups.flatMap((g) => g.fields).find((f) => f.key === PROVIDER_SETTINGS);
	if (!anchor) return groups;
	const metas = providerFieldMetas(providers, anchor);
	return groups.map((g) => ({
		...g,
		fields: [...g.fields.filter((f) => f.key !== PROVIDER_SETTINGS), ...metas.filter((m) => m.group === g.name)]
	}));
}

/** `config` with every provider setting also under its form key. */
export function withProviderValues(config: Record<string, unknown>): Record<string, unknown> {
	const nested = (config[PROVIDER_SETTINGS] ?? {}) as ProviderSettingsValues;
	const flat = Object.entries(nested).flatMap(([id, values]) =>
		Object.entries(values ?? {}).map(([name, value]) => [providerFieldKey(id, name), value])
	);
	return { ...config, ...Object.fromEntries(flat) };
}

/** The provider settings among `values` (keyed by form key), by provider; null when there are none. */
function nestedSettings(values: Record<string, unknown>): ProviderSettingsValues | null {
	const nested: ProviderSettingsValues = {};
	for (const [key, value] of Object.entries(values)) {
		const parsed = parseProviderFieldKey(key);
		if (parsed) (nested[parsed.provider] ??= {})[parsed.name] = value;
	}
	return Object.keys(nested).length ? nested : null;
}

function withoutProviderKeys(values: Record<string, unknown>): Record<string, unknown> {
	return Object.fromEntries(Object.entries(values).filter(([key]) => !parseProviderFieldKey(key)));
}

/** A form's save as the config PATCH takes it: its provider settings under `provider_settings`, by provider. */
export function nestProviderSettings(payload: Record<string, unknown>): Record<string, unknown> {
	const nested = nestedSettings(payload);
	const rest = withoutProviderKeys(payload);
	return nested ? { ...rest, [PROVIDER_SETTINGS]: nested } : rest;
}

/** `config` with `saved` (keyed by form key) folded in, its provider settings merged into each provider's own. */
export function foldProviderValues<T extends object>(config: T, saved: Record<string, unknown>): T {
	const nested = nestedSettings(saved);
	const current = ((config as Record<string, unknown>)[PROVIDER_SETTINGS] ?? {}) as ProviderSettingsValues;
	const merged = Object.fromEntries(
		Object.entries(nested ?? {}).map(([id, values]) => [id, { ...current[id], ...values }])
	);
	const providerSettings = nested ? { [PROVIDER_SETTINGS]: { ...current, ...merged } } : {};
	return { ...config, ...withoutProviderKeys(saved), ...providerSettings };
}

/** Whether `provider`'s settings switch it off (its `enabled` switch false); a provider without the switch is on. */
export function providerSwitchedOff(settings: object | null | undefined, provider: string): boolean {
	return ((settings ?? {}) as ProviderSettingsValues)[provider]?.enabled === false;
}

/** Provider id -> whether its settings hold a saved secret: its API key, which the config view masks. */
export function keyedProviders(settings: object | null | undefined): Record<string, boolean> {
	const byProvider = (settings ?? {}) as ProviderSettingsValues;
	return Object.fromEntries(
		Object.entries(byProvider).map(([id, values]) => [id, Object.values(values ?? {}).includes(HIDDEN_SECRET)])
	);
}
