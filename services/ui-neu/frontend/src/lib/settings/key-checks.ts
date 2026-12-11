// Which settings fields hold a key POST /api/config/keys/{name}/check can check: MakeMKV's, and each provider's API
// key when the provider list says the provider has a key check.
import { providerSetting } from '$lib/settings/provider-settings';

const MAKEMKV_KEY = 'makemkv_key';
const MAKEMKV_CHECK = 'makemkv';

/** The name the key check takes for the key in field `fieldKey`; undefined for a field with no key check. */
export function keyCheckName(fieldKey: string): string | undefined {
	if (fieldKey === MAKEMKV_KEY) return MAKEMKV_CHECK;
	const found = providerSetting(fieldKey);
	const checked = found?.field.type === 'secret' && found.provider.capabilities.includes('key_check');
	return checked ? found.provider.id : undefined;
}

/** The service a field's key check asks, for "Couldn't reach {service}". */
export function keyCheckService(fieldKey: string): string {
	return fieldKey === MAKEMKV_KEY ? 'MakeMKV' : (providerSetting(fieldKey)?.provider.label ?? fieldKey);
}
